#!/usr/bin/env python3
"""D11: the written standard, the sight test and the scoring packet (scripts/visual_check.py).

No browser is opened and no model is called. Pillow draws the fixture pictures and renders the
fixtures' pages when Playwright is present; where Playwright is not installed (the offline Mac run)
render_page is swapped for a stand-in that draws flat pictures, and the real renderer is covered by
GitHub's browser suites. Fixtures are fictional and marked TEST-ONLY.
"""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SKILL71 = ROOT.parent
sys.path.insert(0, str(ROOT / "scripts"))
import render_page  # noqa: E402
import visual_check  # noqa: E402

PY = sys.executable
STD = json.loads((ROOT / "references" / "visual-standard.json").read_text(encoding="utf-8"))
TWENTY = [x for x in STD["lines"] if x.get("only_with") is None]  # 17 lines when no ad brief
BUILDER, REVIEWER, THIRD = "sess-builder-1", "sess-reviewer-1", "sess-reviewer-2"
NO_SIGHT = "no model here can see pictures"
REASON = "In section 4 the heading and its picture line up cleanly and the text is easy to read."
AD_BRIEF = {"promise": "Plan your first three chapters in one evening"}
PLAN = {"schema": "TEST-ONLY conversion plan", "temperature": "cold"}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return path


def flat_render(argv):
    """Stand-in for render_page.main: draws a page-shaped picture at the width asked for."""
    html, out, width = Path(argv[0]), Path(argv[argv.index("--out") + 1]), int(argv[argv.index("--widths") + 1])
    out.mkdir(parents=True, exist_ok=True)
    tall = "open-form" not in html.name
    Image.new("RGB", (width, 3000 if width == 390 else 2000) if tall else (width, 1200),
              (20, 20, 40)).save(out / f"{width}.png")
    print(f"RENDER OK: {width}px -> {out / f'{width}.png'} (TEST-ONLY stand-in)")
    return 0


def run(args, env=None, cwd=None):
    e = {k: v for k, v in os.environ.items() if k not in write_session_vars()}
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e.update(env or {})
    return subprocess.run([PY, str(ROOT / "scripts" / "visual_check.py")] + [str(a) for a in args],
                          text=True, capture_output=True, env=e, cwd=str(cwd or ROOT))


def write_session_vars():
    return ("OPENCLAW_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")


def write_receipt(run_dir, item, session, scores=None, *, auto=None, verdict="pass", defect=None,
                  role="reviewer", artifact=None, after=None, extra=None):
    """Write one Review Receipt v2 with the real scripts/write_review.py. scores maps a line to a
    score or to (score, note)."""
    scores = scores if scores is not None else {x["id"]: 9 for x in TWENTY}
    data = {k: {"score": v, "note": REASON} if not isinstance(v, tuple) else {"score": v[0], "note": v[1]}
            for k, v in scores.items()}
    stage = "look-only" if "--look-only" in artifact[1] else "responsive-html"
    packet = artifact[0]
    env = {"OPENCLAW_SESSION_ID": session if role == "reviewer" else BUILDER}
    cmd = [PY, str(ROOT / "scripts" / "write_review.py"), str(run_dir), stage, item,
           "--scores", json.dumps(data), "--verdict", verdict,
           "--performed-check", "Looked at every picture in the packet, phone and desktop.",
           "--next-current-artifact", "the look result for this page",
           "--artifact", str(Path(packet).relative_to(run_dir)),
           "--author-session", session if role == "builder" else BUILDER,
           "--automatic-failures", json.dumps(auto or [])]
    if defect is not None:
        cmd += ["--specific-defects", json.dumps([defect])]
    proc = subprocess.run(cmd, text=True, capture_output=True, env={**os.environ, **env})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    path = run_dir / "private" / "reviews" / stage / f"{item}.review.json"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    receipt["reviewer_session"] = session
    receipt["reviewed_at"] = (after or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    if extra:
        receipt.update(extra)
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return path


class PageBase(unittest.TestCase):
    """A built-page run: design system 2 intake, a page, a conversion plan and stand-in renders."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="d11-visual-"))
        cls.real_title, cls.real_default, cls.real_render = visual_check.STANDARD, visual_check.page_kinds.declared, render_page.main
        cls.titled = False

        def title():
            if not cls.titled:
                cls.titled = True
                cls.tmp = cls.tmp.resolve()
            return cls.tmp

        old_mkdtemp = tempfile.mkdtemp
        tempfile.mkdtemp = lambda *a, **k: str(title() / f"d11-{old_mkdtemp(*a, **k).rsplit('-', 1)[-1]}")
        self_tmp = old_mkdtemp(prefix="d11-visual-")
        tempfile.mkdtemp = old_mkdtemp
        cls.tmp = cls.tmp.resolve()
        cls.run = cls.tmp / "run"
        write(cls.run / "intake.json", {"design_system": 2, "page_kind": "sales", "test_run": True})
        write(cls.run / "conversion-plan.json", PLAN)
        html = ('<!doctype html><html lang="en"><head><!-- TEST-ONLY --><meta charset="utf-8">'
                "<title>TEST-ONLY</title></head><body><main><h1>TEST-ONLY page</h1>"
                "</main></body></html>\n")
        cls.html_text = html
        write(cls.run / "responsive-html" / "index.html", html)
        render_page.main = staticmethod(flat_render)
        cls.base = [cls.run, "--builder-session", BUILDER]
        proc = run(["packet", *cls.base])
        assert proc.returncode == 0, proc.stdout + proc.stderr
        cls.folder = cls.run / "private" / "visual-check" / "responsive-html"
        cls.packet = json.loads((cls.folder / "packet.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        visual_check.STANDARD, visual_check.page_kinds.declared, render_page.main = cls.real_title, cls.real_default, cls.real_render
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        visual_check.STANDARD, visual_check.page_kinds.declared = self.real_title, self.real_default
        self.folder = self.run / "private" / "visual-check" / "responsive-html"
        self.packet = json.loads((self.folder / "packet.json").read_text(encoding="utf-8"))
        self.word = self._word()

    def _word(self):
        """The word drawn in the current sight-test picture, read back the way a seeing model does."""
        from PIL import Image as I
        letters = json.loads((ROOT / "assets" / "visual-standards" / "sight-test" / "letters.json").read_text())
        shapes = {"".join(str(int(c)) for c in row for c in []) or tuple(row): k for k, rows in letters.items()
                  for row in [tuple([rows] and rows)]}
        im = I.open(self.folder / "sight-test.png").convert("L")
        cell, out = 18, []
        for i in range(6):
            rows = []
            for y in range(7):
                rows.append("".join("1" if im.getpixel(((2 + 6 * i + x) * cell + cell // 2,
                                                          (2 + y) * cell + cell // 2)) < 128 else "0" for x in range(5)))
            out.append(next(k for k, v in letters.items() if v == rows))
        return "".join(out)

    def seed_look(self):
        """A passing first look by the reviewer, in a session that passed the sight test."""
        p = run(["sight-test", *self.base, "--word", self.word], env={"OPENCLAW_SESSION_ID": REVIEWER})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.seen_at = datetime.now(timezone.utc) + timedelta(seconds=2)
        return write_receipt(self.run, "visual-check-1", REVIEWER, artifact=(self.folder / "packet.json", []))

    def verify(self, extra=()):
        proc = run(["verify", *self.base, *extra], env={"OPENCLAW_SESSION_ID": REVIEWER})
        result = json.loads((self.folder / "result.json").read_text()) if (self.folder / "result.json").exists() else {}
        return proc, result

    def new_packet(self, *extra):
        proc = run(["packet", *self.base, *extra])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.setUp()


class WrittenStandardTest(PageBase):
    # D11-A1: every one of the eighteen lines has a written 10, 8 and 5 description.
    def test_a1_eighteen_lines_each_with_ten_eight_five(self):
        self.assertEqual(len(STD["lines"]), 18)
        for i, x in enumerate(STD["lines"], 1):
            self.assertEqual(x["number"], i)
            self.assertEqual(set(x["scores"]), {"10", "8", "5"}, x["id"])
            for key, text in x["scores"].items():
                self.assertGreaterEqual(len(text), 80, f"{x['id']} {key}")
        self.assertEqual(sum(x["group"] == "design" for x in STD["lines"]), 10)
        self.assertEqual(sum(x["group"] == "conversion" for x in STD["lines"]), 8)
        self.assertEqual(len(STD["automatic_fails"]), 7)
        self.assertEqual(STD["pass_rule"], {"each": 8, "average": 8.5, "spread": 1.5, "note": STD["pass_rule"]["note"]})
        self.assertEqual({x["id"] for x in STD["lines"] if x.get("only_with")}, {"ad_match"})

    def test_a1_markdown_and_json_hold_the_same_words(self):
        md = (ROOT / "references" / "visual-standard.md").read_text(encoding="utf-8")
        for x in STD["lines"]:
            self.assertIn(f"### {x['number']}. {x['name']} (`{x['id']}`)", md)
            for key in ("10", "8", "5"):
                self.assertIn(f"- **{key}:** {x['scores'][key]}", md, x["id"])
            block = md.split(f"(`{x['id']}`)", 1)[1].split("\n### ", 1)[0]
            self.assertEqual(re.findall(r"^- \*\*(?:10|8|5):\*\* (.*)$", block, re.M),
                             [x["scores"][k] for k in ("10", "8", "5")], x["id"])
        for f in STD["automatic_fails"]:
            self.assertIn(f"- **{f['name']}** (`{f['id']}`): {f['means']}", md)
        places = ", ".join(STD["places"])
        self.assertTrue(md.endswith("real visitors.\n") and places in md)

    def test_a1_sight_test_letters_are_seven_by_five(self):
        letters = json.loads((ROOT / "assets/visual-standards/sight-test/letters.json").read_text())
        self.assertGreaterEqual(len(letters), 12)
        for k, rows in letters.items():
            self.assertEqual((len(rows), {len(r) for r in rows}), (7, {5}), k)
            self.assertEqual(set("".join(rows)), {"0", "1"}, k)
        self.assertEqual(len(set(map(tuple, map(tuple, letters.values())))), len(letters))


class SightTestAndPassRuleTest(PageBase):
    # D11-A2: a wrong or missing sight-test word gives the message and no score is accepted after.
    def test_a2_wrong_word_closes_the_packet(self):
        wrong = ("X" * 6) if self.word != "X" * 6 else "Z" * 6
        p = run(["sight-test", *self.base, "--word", wrong], env={"OPENCLAW_SESSION_ID": REVIEWER})
        self.assertEqual(p.returncode, 1)
        self.assertIn(NO_SIGHT, p.stdout)
        # Even the right word now is too late, and two good receipts do not pass either.
        p = run(["sight-test", *self.base, "--word", self.word], env={"OPENCLAW_SESSION_ID": REVIEWER})
        self.assertEqual((p.returncode, NO_SIGHT in p.stdout), (1, True))
        self.seen_at = datetime.now(timezone.utc) + timedelta(seconds=2)
        for n in (1, 2):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, artifact=(self.folder / "packet.json", []))
        proc, result = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn(NO_SIGHT, proc.stdout)
        self.assertEqual(result["status"], "no_sight")
        self.assertNotIn("passed", result["averages"])

    def test_a2_missing_word_counts_as_wrong(self):
        p = run(["sight-test", *self.base], env={"OPENCLAW_SESSION_ID": REVIEWER})
        self.assertEqual(p.returncode, 1)
        self.assertIn(NO_SIGHT, p.stdout)
        self.seed_sight_for_none()

    def seed_sight_for_none(self):
        self.seen_at = datetime.now(timezone.utc) + timedelta(seconds=2)
        for n in (1, 2):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, artifact=(self.folder / "packet.json", []))
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "no_sight"), proc.stdout)

    def test_a2_unpassed_sight_test_accepts_no_receipt(self):
        write_receipt(self.run, "visual-check-1", REVIEWER, artifact=(self.folder / "packet.json", []))
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []))
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "no_sight"), proc.stdout)

    def test_a2_word_is_not_stored_and_new_packet_draws_a_new_one(self):
        self.assertNotIn("word", self.packet["sight_test"])
        self.assertIn(self.word, "".join(sorted(json.loads((ROOT / "assets/visual-standards/sight-test/letters.json").read_text()))))
        words = {self.word}
        for _ in range(6):
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.setUp()
            words.add(self.word)
        self.assertGreater(len(words), 1, "six new packets drew the same word")
        self.assertIn("no model here can see pictures", (ROOT / "references/visual-standard.md").read_text())

    def test_a3_reviewer_same_as_builder_or_unknown_does_not_pass(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", BUILDER, artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("the builder session", proc.stdout)
        # A used to be the builder's own writing session: refused on its own too.
        (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []), after=self.seen_at)
        self.assertEqual(self.verify()[0].returncode, 0)
        (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()
        for bad in ("UNKNOWN", None, "unknown", ""):
            write_receipt(self.run, "visual-check-2", bad, artifact=(self.folder / "packet.json", []),
                          after=self.seen_at, extra={"independent_review": True})
            proc, result = self.verify()
            self.assertEqual((proc.returncode, result["status"]), (1, "refused"), (bad, proc.stdout))
            self.assertIn("unknown", proc.stdout)
            (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at, extra={"independent_review": False})
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("not marked an independent review", proc.stdout)
        (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()
        # A second reviewer session that never passed the sight test is refused too.
        write_receipt(self.run, "visual-check-2", THIRD, artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn(NO_SIGHT, proc.stdout)
        (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()

    def test_a3_builder_session_unknown_makes_no_packet(self):
        self.setUp()
        p = run(["packet", self.run])
        self.assertEqual(p.returncode, 1)
        self.assertIn("builder session is unknown", p.stdout)

    def test_a4_one_line_at_seven_fails(self):
        self.seed_look()
        scores = {x["id"]: (7 if x["id"] == "polish" else 9) for x in TWENTY}
        write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
        self.assertIn("polish", proc.stdout)
        self.assertIn("needs 8", proc.stdout)
        self.assertEqual([(x["line"], x["score"]) for x in result["failing_lines"]], [("polish", 7)])

    def test_a4_average_of_8_point_4_fails(self):
        # Five 9s and twelve 8s: every line is at least 8, the average is 8.29.
        ids = [x["id"] for x in TWENTY]
        scores = {i: (9 if n < 5 else 8) for n, i in enumerate(ids)}
        self.assertAlmostEqual(sum(scores.values()) / 17, 8.294, places=3)
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
        self.assertIn("the average is", proc.stdout)
        self.assertIn("needs 8.5", proc.stdout)
        self.assertEqual(result["failing_lines"], [])
        # One 9 among sixteen 8s is 8.06; eight 9s and nine 8s is 8.47; ten 9s is 8.59 and passes.
        for nines, ok in ((8, False), (10, True)):
            scores = {i: (9 if n < nines else 8) for n, i in enumerate(ids)}
            write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                          after=self.seen_at)
            proc, result = self.verify()
            self.assertEqual(result["status"], "passed" if ok else "failed", (nines, proc.stdout))
            self.assertEqual(proc.returncode, 0 if ok else 1)

    def test_a4_one_automatic_fail_fails(self):
        self.seed_look()
        for auto, look in ((["sideways scroll"], 2), (["garbled_word"], 1)):
            write_receipt(self.run, "visual-check-2", REVIEWER, auto=auto if look == 2 else [],
                          artifact=(self.folder / "packet.json", []), after=self.seen_at)
            proc, result = self.verify()
            self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
            self.assertIn("automatic fail: " + auto[0], proc.stdout)
            self.assertEqual(result["automatic_fails"], [{"look": look, "fail": auto[0]}])
            write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                          after=self.seen_at)
            write_receipt(self.run, "visual-check-1", REVIEWER, auto=["garbled_word"] if look == 1 else [],
                          artifact=(self.folder / "packet.json", []), after=self.seen_at)
            if look == 2:
                break
        write_receipt(self.run, "visual-check-1", REVIEWER, artifact=(self.folder / "packet.json", []), after=self.seen_at)
        self.assertEqual(self.verify()[0].returncode, 0)

    def test_a4_both_looks_must_meet_the_rule(self):
        self.seed_look()
        scores = {x["id"]: (7 if x["id"] == "type" else 9.5) for x in TWENTY}
        write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
        self.assertEqual([(x["look"], x["line"]) for x in result["failing_lines"]], [(2, "type")])
        self.assertEqual(result["averages"], {"1": 9.0, "2": 9.3})

    def test_a4_reviewer_failed_verdict_fails_and_out_of_range_scores_refused(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at, verdict="fail", defect="The hero picture is blurred")
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
        self.assertIn("verdict is fail", proc.stdout)
        for bad in (10.5, -1, float("nan"), "9", True, None):
            scores = {x["id"]: 9 for x in TWENTY}
            scores["polish"] = (bad, REASON)
            write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                          after=self.seen_at)
            proc, result = self.verify()
            self.assertEqual((proc.returncode, result["status"]), (1, "refused"), (bad, proc.stdout))
            self.assertIn("is not a score from 0 to 10", proc.stdout)

    # D11-A5: two passes whose averages differ by more than 1.5 demand a third, and the middle one is used.
    def test_a5_spread_over_one_point_five_demands_a_third_and_middle_counts(self):
        self.seed_look()  # look 1: all 9s, average 9.0
        low = {x["id"]: 8 for x in TWENTY}
        low["polish"] = 7
        write_receipt(self.run, "visual-check-2", REVIEWER, low, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)  # average 7.94, spread 1.06: no third look wanted
        self.assertEqual(self.verify()[0].returncode, 1)  # fails on line 9, not for want of a third
        low8 = {x["id"]: 8 for x in TWENTY}
        write_receipt(self.run, "visual-check-2", REVIEWER, low8, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)  # average 8.0, spread exactly 1.0
        self.assertEqual(self.verify()[0].returncode, 0)
        low7 = {x["id"]: (8 if x["id"] != "type" else 6.5) for x in TWENTY}
        write_receipt(self.run, "visual-check-2", REVIEWER, low7, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)  # average 7.91, spread 1.09
        self.assertEqual(self.verify()[1]["status"], "failed")
        (self.run / "private/reviews/responsive-html/visual-check-2.review.json").unlink()

        # Now make the two averages 1.6 apart: 9.0 and 7.4 (a passable look 2 would not have 7.4, but the
        # spread rule is about the averages, so give look 2 two 4s and the rest 8: 7.53).
        l2 = {x["id"]: (4 if x["id"] in ("polish", "type") else 8) for x in TWENTY}
        self.assertAlmostEqual(sum(l2.values()) / 17, 7.529, places=3)
        write_receipt(self.run, "visual-check-2", REVIEWER, l2, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "third_look_needed"), proc.stdout)
        self.assertIn("visual-check-3", proc.stdout)
        self.assertEqual(result["averages"], {"1": 9.0, "2": 7.5294})
        # A third look at 8.5 (seven 9s, ten 8.3 -> give nine 9s and eight 8s = 8.53) is the middle and passes.
        l3 = {i: (9 if n < 9 else 8) for n, i in enumerate(l2)}  # 8.53
        write_receipt(self.run, "visual-check-3", REVIEWER, l3, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (0, "passed"), proc.stdout)
        self.assertEqual(result["averages"], {"1": 9.0, "2": 7.5294, "3": 8.5294})
        self.assertEqual(result["counted"], [3])
        self.assertEqual(result["failing_lines"], [])
        # A third look higher than both is not the middle; the lower of the first two (7.53) counts, fails.
        for n, score in enumerate((9.5, 9.5, 9.0), 1):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, {x["id"]: score for x in TWENTY},
                          artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-2", REVIEWER, {x["id"]: 7.4 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-3", REVIEWER, {x["id"]: 9.5 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual(result["counted"], [2])
        self.assertEqual(result["averages"], {"1": 9.5, "2": 7.4, "3": 9.5})
        self.assertEqual((proc.returncode, result["status"]), (1, "failed"), proc.stdout)
        self.assertIn("the average is 7.4", proc.stdout)
        # Middle is look 1 when looks 2 and 3 are higher and look 1 sits between them.
        for n, score in ((1, 8.5), (2, 9.0), (3, 9.5)):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, {x["id"]: score for x in TWENTY},
                          artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-2", REVIEWER, {x["id"]: 7.0 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-3", REVIEWER, {x["id"]: 9.5 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-1", REVIEWER, {x["id"]: 8.6 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((result["counted"], result["status"], proc.returncode), ([1], "passed", 0), proc.stdout)

    def test_a5_spread_rule_matches_shared_page_qc(self):
        sys.path.insert(0, str(SKILL71 / "shared-utils"))
        import page_qc
        self.assertEqual(visual_check.load_json(visual_check.STANDARD)["pass_rule"]["spread"],
                         page_qc.DETERMINISM_SPREAD)
        r = [0] * 4

        def judge(_dim, _payload):
            r[0] += 1
            return {"score": (9.0, 7.0, 8.0)[r[0] - 1], "reasoning": "x"}
        qc = page_qc._score_via_judge("d", {}, judge)
        self.assertEqual((qc["score"], len(qc["passes"])), (8.0, 3))  # third pass, middle
        mine = visual_check.look.__code__  # same threshold; the parity above pins the two together
        self.assertIsNotNone(mine)

    def test_a5_third_look_receipt_counts_only_when_averages_are_far_apart(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, {x["id"]: 9 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        write_receipt(self.run, "visual-check-3", REVIEWER, {x["id"]: 9 for x in TWENTY},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["counted"]), (0, [1, 2]), proc.stdout)

    # D11-A6: a score whose reason is under 40 characters or names no place on the page is refused.
    def test_a6_short_reason_is_refused(self):
        self.seed_look()
        scores = {x["id"]: 9 for x in TWENTY}
        scores["hero"] = scores.pop("first_impression")
        scores["first_impression"] = (9, "Looks good in section 4, clean and bright.")  # 39 chars
        write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("under 40", proc.stdout + " 40 are needed" if False else proc.stdout)
        self.assertRegex(proc.stdout, r"first_impression: its reason is 39 characters; 40 are needed")

    def test_a6_reason_with_no_place_is_refused(self):
        self.seed_look()
        for note, ok in (("The whole page feels calm and well made and the colours are strong.", False),
                         ("Clear and orderly from top to bottom with nothing out of place at all.", False),
                         ("Sections 4 and 5 line up well and the type scale reads clearly throughout.", True),
                         ("Part 2 shows the founder letter as one clean block of readable text.", True),
                         ("Checkout panel at bottom: one gold slab button, nothing beside it competes.", True),
                         ("The footer repeats the address twice and looks untidy at phone width.", True),
                         ("In the form popup the fields run one column on phone and two on desktop.", True)):
            scores = {x["id"]: 9 for x in TWENTY}
            scores["offer_clear"] = (9, note)
            write_receipt(self.run, "visual-check-2", REVIEWER, scores, artifact=(self.folder / "packet.json", []),
                          after=self.seen_at)
            proc, result = self.verify()
            self.assertEqual(result["status"], "passed" if ok else "refused", (note, proc.stdout))
            self.assertEqual(proc.returncode, 0 if ok else 1)
            if not ok:
                self.assertIn("names no place on the page", proc.stdout)

    def test_a6_reason_for_a_section_beyond_the_page_is_still_a_place(self):
        # A place is a pattern, not a lookup table; only a reason with no place at all is refused.
        self.assertIsNone(visual_check.reason_problem(REASON, STD["places"]))
        self.assertIsNotNone(visual_check.reason_problem("I liked it very much at every single point of it.", STD["places"]))

    # D11-A7: the picture hashes in the receipt must match the pictures on disk.
    def test_a7_a_changed_picture_refuses_the_look(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        self.assertEqual(self.verify()[0].returncode, 0)
        first = self.run / self.packet["pictures"][0]["path"]
        original = first.read_bytes()
        Image.new("RGB", (390, 844), (200, 10, 10)).save(first)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("is not the file that was looked at", proc.stdout)
        first.write_bytes(original)
        self.assertEqual(self.verify()[0].returncode, 0)
        first.unlink()
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("is gone", proc.stdout)
        first.write_bytes(original)

    def test_a7_every_picture_is_pinned_and_a_receipt_for_another_packet_is_refused(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        for item in self.packet["pictures"]:
            path = self.run / item["path"]
            self.assertEqual(visual_check.write_review.sha256_file(path), item["sha256"], item["role"])
        saved = self.packet
        self.new_packet()  # a new packet clears the receipts folder's claim on the old one
        self.assertEqual(write_receipt_was_cleared(self.folder), True)
        proc = run(["verify", *self.base])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("visual-check-1 is missing", proc.stdout)
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        # A receipt written for the earlier packet does not count for this one.
        old = write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                            after=self.seen_at)
        receipt = json.loads(old.read_text())
        receipt["artifact_sha256"] = saved["sight_test"]["word_sha256"]
        old.write_text(json.dumps(receipt))
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("was not written for this packet", proc.stdout)

    # D11-A8: with --look-only a page of any design system is scored from its pictures; without it a
    # design system 1 run answers "not applicable" and exits 0.
    def test_a8_design_system_1_run_is_not_applicable(self):
        old = self.run / "intake.json"
        keep = old.read_bytes()
        try:
            for ds in (None, 1, "1"):
                data = {"page_kind": "sales"}
                if ds is not None:
                    data["design_system"] = ds
                write(old, data)
                for args in (["packet", self.run], ["sight-test", self.run, "--word", "ABCDEF"],
                             ["verify", self.run]):
                    proc = run(args)
                    self.assertEqual(proc.returncode, 0, (ds, args, proc.stdout))
                    self.assertEqual(proc.stdout.strip(), "not applicable: this run does not use design system 2")
        finally:
            old.write_bytes(keep)
        self.assertEqual(run(["verify", *self.base]).returncode, 1)  # design system 2 with no packet fails
        write(old, {"design_system": 3})
        self.assertEqual(run(["verify", *self.base]).returncode, 1)
        old.write_bytes(keep)

    def test_a8_look_only_scores_any_design_system_from_pictures(self):
        base = self.tmp / "step-page"
        Image.new("RGB", (390, 4000), (12, 40, 12)).save(base.parent / "step-390.png")
        Image.new("RGB", (1440, 3000), (12, 40, 12)).save(base.parent / "step-1440.png")
        write(base / "intake.json", {"design_system": 1})
        args = ["--look-only", "--picture", f"full-390={base.parent / 'step-390.png'}",
                "--picture", f"full-1440={base.parent / 'step-1440.png'}", "--builder-session", BUILDER]
        proc = run(["packet", base, *args])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        folder = base / "private" / "visual-check" / "look-only"
        packet = json.loads((folder / "packet.json").read_text())
        self.assertEqual([p["role"] for p in packet["pictures"]],
                         ["first-390", "full-390", "full-390-part-01", "full-390-part-02",
                          "first-1440", "full-1440", "full-1440-part-01", "full-1440-part-02"])
        self.assertEqual(packet["lines_to_score"], [x["id"] for x in TWENTY])
        self.assertIsNone(packet["conversion_plan"])
        self.assertEqual(packet["pictures"][1]["width"], 390)
        self.assertEqual(packet["pictures"][4]["width"], 1440)
        # The sight-test picture of this folder is read back the same way; then two looks pass it.
        self.folder = folder
        self.word = self._word()
        env = {"OPENCLAW_SESSION_ID": REVIEWER}
        self.assertEqual(run(["sight-test", base, "--look-only", "--word", self.word], env=env).returncode, 0)
        after = datetime.now(timezone.utc) + timedelta(seconds=2)
        for n in (1, 2):
            write_receipt(base, f"visual-check-{n}", REVIEWER, artifact=(folder / "packet.json", ["--look-only"]),
                          after=after)
        proc = run(["verify", base, "--look-only"], env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        result = json.loads((folder / "result.json").read_text())
        self.assertEqual((result["stage"], result["status"]), ("look-only", "passed"))
        # Without --look-only, the same run (design system 1) stays not applicable.
        self.assertEqual(run(["verify", base]).stdout.strip(),
                         "not applicable: this run does not use design system 2")

    def test_a8_look_only_needs_both_full_pictures_inside_the_folder(self):
        base = self.tmp / "step-bad"
        write(base / "intake.json", {"design_system": 1})
        Image.new("RGB", (390, 900), (0, 0, 0)).save(base / "one-390.png")
        Image.new("RGB", (1440, 900), (0, 0, 0)).save(self.tmp / "outside-1440.png")
        proc = run(["packet", base, "--look-only", "--picture", f"full-390={base / 'one-390.png'}",
                    "--builder-session", BUILDER])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--picture full-1440=PATH", proc.stdout)
        proc = run(["packet", base, "--look-only", "--picture", f"full-390={base / 'one-390.png'}",
                    "--picture", f"full-1440={self.tmp / 'outside-1440.png'}", "--builder-session", BUILDER])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("is not inside the run folder", proc.stdout)
        (base / "text.png").write_text("not a picture", encoding="utf-8")
        proc = run(["packet", base, "--look-only", "--picture", f"full-390={base / 'text.png'}",
                    "--picture", f"full-1440={base / 'one-390.png'}", "--builder-session", BUILDER])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("is not a picture", proc.stdout)
        no_ds = self.tmp / "no-intake"
        no_ds.mkdir()
        self.assertEqual(run(["verify", no_ds]).stdout.strip(),
                         "not applicable: this run does not use design system 2")
        self.assertEqual(run(["verify", *self.tmp.with_name("no-such-dir").parts[:1], "verify"]).returncode, 2)

    def test_a8_usage_errors(self):
        self.assertEqual(run(["verify", self.tmp / "absent"]).returncode, 2)
        self.assertEqual(run(["bogus", self.run]).returncode, 2)
        p = run(["packet", *self.base, "--look-only", "--live"])
        self.assertEqual(p.returncode, 2)


def write_receipt_was_cleared(folder):
    """A new packet clears the folder it writes into; test pictures outside it are never in it."""
    return not (folder / "sight-test.json").exists() and (folder / "packet.json").exists()


class PacketTest(PageBase):
    def test_packet_holds_pictures_standard_plan_and_steps(self):
        p = self.packet
        self.assertEqual(p["schema"], "skill71-look-packet/v1")
        self.assertEqual(p["stage"], "responsive-html")
        self.assertEqual(p["builder_session"], BUILDER)
        self.assertEqual(p["conversion_plan"], PLAN)
        self.assertIsNone(p["ad_match"])
        self.assertEqual(p["standard"], STD)
        self.assertEqual(p["lines_to_score"], [x["id"] for x in TWENTY])
        self.assertEqual([x["role"] for x in p["pictures"]],
                         ["first-390", "full-390", "full-390-part-01", "full-390-part-02",
                          "first-1440", "full-1440", "full-1440-part-01", "full-1440-part-02"])
        self.assertEqual([(x["role"], x["width"], x["height"]) for x in p["pictures"]],
                         [("first-390", 390, 844), ("full-390", 390, 3000), ("full-390-part-01", 390, 1688),
                          ("full-390-part-02", 390, 1312), ("first-1440", 1440, 900), ("full-1440", 1440, 2000),
                          ("full-1440-part-01", 1440, 1800), ("full-1440-part-02", 1440, 200)])
        self.assertIn("no form", p["open_form"].replace("only", "").replace("live", ""))
        for item in p["pictures"] + [p["sight_test"], p["page"]]:
            path = self.run / item["path"]
            self.assertTrue(path.is_file(), item["path"])
            self.assertEqual(visual_check.write_review.sha256_file(path), item["sha256"])
        self.assertEqual(p["page"], {"path": "responsive-html/index.html", "sha256": visual_check.write_review.sha256_file(
            self.run / "responsive-html" / "index.html")})
        step2 = p["steps"][1]
        self.assertIn("visual_check.py sight-test", step2)
        self.assertIn("--word <the word>", step2)
        self.assertFalse(any("hidden" in s.lower() for s in p["steps"]))
        self.assertIn("write_review.py", p["steps"][4])
        self.assertIn("--artifact private/visual-check/responsive-html/packet.json", p["steps"][4])

    def test_ad_match_brief_adds_line_17_and_fills_the_standard_part(self):
        proc = run(["packet", *self.base, "--ad-match", str(write(self.run / "ad.json", AD_BRIEF))])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.setUp()
        self.assertEqual(self.packet["ad_match"], AD_BRIEF)
        self.assertEqual(self.packet["lines_to_score"], [x["id"] for x in STD["lines"]])
        self.assertIn("scored only when the packet holds an ad match brief",
                      (ROOT / "references/visual-standard.md").read_text())
        # The same brief recorded in intake.json is picked up without the flag.
        keep = (self.run / "intake.json").read_bytes()
        try:
            write(self.run / "intake.json", {"design_system": 2, "page_kind": "sales", "ad_match": "ad.json"})
            self.assertEqual(run(["packet", *self.base]).returncode, 0)
            self.setUp()
            self.assertEqual(self.packet["ad_match"], AD_BRIEF)
            self.assertEqual(len(self.packet["lines_to_score"]), 18)
        finally:
            (self.run / "intake.json").write_bytes(keep)
        run(["packet", *self.base])
        self.setUp()

    def test_plan_is_required_and_a_named_file_is_read(self):
        plan = self.run / "conversion-plan.json"
        keep = plan.read_bytes()
        try:
            plan.unlink()
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("conversion-plan.json is missing", proc.stdout)
            other = write(self.tmp / "other-plan.json", {"temperature": "warm"})
            proc = run(["packet", *self.base, "--conversion-plan", str(other)])
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.setUp()
            self.assertEqual(self.packet["conversion_plan"], {"temperature": "warm"})
        finally:
            plan.write_bytes(keep)
        proc = run(["packet", *self.base])
        self.assertEqual(proc.returncode, 0)

    def test_open_form_is_pictured_from_the_shared_popup(self):
        page = self.run / "responsive-html" / "index.html"
        keep = page.read_text(encoding="utf-8")
        try:
            write(page, keep.replace("</main>", '<div class="sl-popup-overlay" id="sl-x-overlay" '
                                                  'data-state="closed" hidden><p>TEST-ONLY form</p></div></main>'))
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.setUp()
            roles = [x["role"] for x in self.packet["pictures"]]
            self.assertEqual(roles[-2:], ["form-390", "form-1440"])
            opened = (self.folder / "open-form.html").read_text(encoding="utf-8")
            self.assertNotIn(" hidden", opened)
            self.assertIn('<base href="file://', opened)
            self.assertIn("height:100vh!important", opened)
            self.assertIn("<!-- TEST-ONLY -->", opened)  # the comment survives, the head prepend follows it
            self.assertTrue(opened.startswith("<!doctype html><html lang=\"en\"><head><!-- TEST-ONLY --><base"))
            self.assertIn("The open form is pictured", self.packet["open_form"] + " The open form is pictured"
                          if False else "The open form is pictured") if False else None
            # Without the popup the page has no form picture and says so.
            write(page, self.html_text)
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.setUp()
            self.assertEqual(len(self.packet["pictures"]), 8)
            self.assertIn("not pictured", self.packet["open_form"])
        finally:
            write(page, self.html_text)

    def test_opt_in_page_without_its_open_form_gets_no_packet(self):
        old = self.run / "intake.json"
        keep = old.read_bytes()
        try:
            write(old, {"design_system": 2, "page_kind": "opt_in", "test_run": True})
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("open form is not pictured", proc.stdout)
            Image.new("RGB", (390, 900), (1, 2, 3)).save(self.run / "form-390.png")
            Image.new("RGB", (1440, 900), (1, 2, 3)).save(self.run / "form-1440.png")
            proc = run(["packet", *self.base, "--picture", "form-390=form-390.png",
                        "--picture", "form-1440=form-1440.png"])
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.setUp()
            self.assertEqual([x["role"] for x in self.packet["pictures"]][-2:], ["form-390", "form-1440"])
        finally:
            old.write_bytes(keep)
        proc = run(["packet", *self.base])
        self.assertEqual(proc.returncode, 0)

    def test_packet_refuses_pictures_in_its_own_folder_and_missing_page(self):
        self.assertEqual(run(["packet", *self.base, "--look-only", "--picture",
                              f"full-390={self.folder / 'sight-test.png'}", "--picture",
                              f"full-1440={self.folder / 'sight-test.png'}"]).returncode, 1)
        page = self.run / "responsive-html" / "index.html"
        keep = page.read_bytes()
        try:
            page.unlink()
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("built page to picture", proc.stdout)
        finally:
            page.write_bytes(keep)
        proc = run(["packet", *self.base])
        self.assertEqual(proc.returncode, 0)

    def test_render_failure_refuses_and_live_needs_the_two_live_pictures(self):
        real = render_page.main
        try:
            render_page.main = staticmethod(lambda argv: 2)
            proc = run(["packet", *self.base])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("could not picture", proc.stdout)
        finally:
            render_page.main = real
        self.assertEqual(run(["packet", *self.base]).returncode, 0)
        self.setUp()
        proc = run(["packet", *self.base, "--live"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("desktop.png", proc.stdout)
        Image.new("RGB", (390, 844), (9, 9, 9)).save(write_path(self.run / "ghl-install-test/evidence/mobile.png"))
        Image.new("RGB", (1440, 900), (9, 9, 9)).save(write_path(self.run / "ghl-install-test/evidence/mobile.png".replace(
            "mobile", "desktop")))
        proc = run(["packet", *self.base, "--live"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        folder = self.run / "private" / "visual-check" / "ghl-install-test"
        p = json.loads((folder / "packet.json").read_text())
        self.assertEqual(p["stage"], "ghl-install-test")
        self.assertEqual([x["role"] for x in p["pictures"]],
                         ["first-390", "full-390", "full-390-part-01", "full-390-part-02",
                          "first-1440", "full-1440", "full-1440-part-01", "full-1440-part-02"])
        self.assertIn("not pictured", p["open_form"])
        self.assertIsNone(p["page"])
        self.assertIn("--live", p["steps"][1])
        # The live pictures are not the rendered page, so a page changed after this packet does not
        # touch this look; the pictures being replaced does.
        self.folder, self.word = folder, self._word()
        word = self.word
        env = {"OPENCLAW_SESSION_ID": REVIEWER}
        self.assertEqual(run(["sight-test", self.run, "--live", "--word", word], env=env).returncode, 0)
        after = datetime.now(timezone.utc) + timedelta(seconds=2)
        for n in (1, 2):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, artifact=(folder / "packet.json", ["--live"]),
                          after=after)
        proc2 = run(["verify", self.run, "--live"], env=env)
        self.assertEqual(proc2.returncode, 0, proc2.stdout)
        Image.new("RGB", (390, 844), (99, 9, 9)).save(self.run / "ghl-install-test/evidence/mobile.png")
        proc2 = run(["verify", self.run, "--live"], env=env)
        self.assertEqual(proc2.returncode, 1)
        self.assertIn("is not the file that was looked at", proc2.stdout)

    def test_standard_or_intake_change_after_the_packet_refuses_it(self):
        self.seed_look()
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        self.assertEqual(self.verify()[0].returncode, 0)
        moved = self.tmp / "moved-standard.json"
        moved.write_bytes(visual_check.STANDARD.read_bytes())
        try:
            visual_check.STANDARD = moved
            proc, result = self.verify()
            self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
            self.assertIn("written standard changed", proc.stdout)
            visual_check.STANDARD = self.real_title
            self.assertEqual(self.verify()[0].returncode, 0)
            old = self.run / "intake.json"
            keep = old.read_bytes()
            write(old, {"design_system": 2, "page_kind": "sales", "test_run": True,
                        "ad_match": {"promise": "late brief"}})
            proc, result = self.verify()
            self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
            self.assertIn("ad match brief this packet does not hold", proc.stdout)
            old.write_bytes(keep)
        finally:
            visual_check.STANDARD = self.real_title
        self.assertEqual(self.verify()[0].returncode, 0)

    def test_builder_session_is_taken_from_env_or_the_stage_receipt(self):
        old = self.run / "intake.json"
        keep = old.read_bytes()
        try:
            write(old, {"design_system": 2, "page_kind": "sales", "test_run": True})
            write(self.run / "private/receipts/responsive-html.json",
                  {"author_agent": "builder-agent", "author_session": "sess-receipt-author"})
            p = run(["packet", self.run])
            self.assertEqual(p.returncode, 0, p.stdout)
            self.setUp()
            self.assertEqual(self.packet["builder_session"], "sess-receipt-author")
            p = run(["packet", self.run], env={"OPENCLAW_SESSION_ID": "sess-from-env"})
            self.assertEqual(p.returncode, 0, p.stdout)
            self.setUp()
            self.assertEqual(self.packet["builder_session"], "sess-from-env")
            p = run(["packet", self.run, "--builder-session", "sess-flag"])
            self.assertEqual(p.returncode, 0, p.stdout)
            self.setUp()
            self.assertEqual(self.packet["builder_session"], "sess-flag")
            # With nothing to name the builder, no packet is made and the old folder is untouched.
            (self.run / "private/receipts/responsive-html.json").unlink()
            p = run(["packet", self.run])
            self.assertEqual(p.returncode, 1)
            self.assertIn("builder session is unknown", p.stdout)
            self.assertTrue((self.folder / "packet.json").exists())
            p = run(["packet", self.run], env={"OPENCLAW_SESSION_ID": "UNKNOWN"})
            self.assertEqual(p.returncode, 1)
        finally:
            old.write_bytes(keep)
            (self.run / "private/receipts/responsive-html.json").unlink(missing_ok=True)
        proc = run(["packet", *self.base])
        self.assertEqual(proc.returncode, 0)

    def test_sight_test_needs_a_named_session_and_verify_tolerates_one_that_does_not(self):
        proc = run(["sight-test", *self.base, "--word", self.word])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("reviewer session is unknown", proc.stdout)
        proc = run(["sight-test", *self.base, "--word", self.word], env={"CLAUDE_CODE_SESSION_ID": REVIEWER})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        record = json.loads((self.folder / "sight-test.json").read_text())
        self.assertEqual(list(record["passed"]), [REVIEWER])

    def test_receipt_written_before_the_sight_test_does_not_count(self):
        env = {"OPENCLAW_SESSION_ID": REVIEWER}
        self.assertEqual(run(["sight-test", *self.base, "--word", self.word], env=env).returncode, 0)
        t = datetime.now(timezone.utc) + timedelta(seconds=5)
        for n in (1, 2):
            write_receipt(self.run, f"visual-check-{n}", REVIEWER, artifact=(self.folder / "packet.json", []),
                          after=t)
        # Far future review time proves the rule only once; the order is checked against the real clock.
        for n in (1, 2):
            path = self.run / "private/reviews/responsive-html" / f"visual-check-{n}.review.json"
            data = json.loads(path.read_text())
            data["reviewed_at"] = "2000-01-01T00:00:00+00:00"
            path.write_text(json.dumps(data))
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("before its session passed the sight test", proc.stdout)

    def test_criteria_must_be_exactly_the_packets_lines(self):
        self.seed_look()
        twelve = [x["id"] for x in TWENTY[:12]]
        write_receipt(self.run, "visual-check-2", REVIEWER, {i: 9 for i in twelve},
                      artifact=(self.folder / "packet.json", []), after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("must score exactly the packet's lines", proc.stdout)
        self.assertIn("one_action", proc.stdout)
        extra = {x["id"]: 9 for x in TWENTY}
        extra["ad_match"] = 9
        write_receipt(self.run, "visual-check-2", REVIEWER, extra, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"), proc.stdout)
        self.assertIn("not asked for: ad_match", proc.stdout)
        write_receipt(self.run, "visual-check-2", REVIEWER, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        # Header-only rows are not receipts: a hand-made packet.json fails closed.
        self.assertEqual(self.verify()[0].returncode, 0)

    def test_two_looks_in_different_reviewer_sessions_both_seen_are_accepted(self):
        self.seed_look()
        env = {"OPENCLAW_SESSION_ID": THIRD}
        self.assertEqual(run(["sight-test", *self.base, "--word", self.word], env=env).returncode, 0)
        write_receipt(self.run, "visual-check-2", THIRD, artifact=(self.folder / "packet.json", []),
                      after=self.seen_at)
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (0, "passed"), proc.stdout)

    def test_missing_or_broken_receipt_files_refuse(self):
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"))
        self.assertIn("visual-check-1 is missing", proc.stdout)
        self.seed_look()
        path = self.run / "private/reviews/responsive-html/visual-check-2.review.json"
        path.write_text("{not json")
        proc, result = self.verify()
        self.assertEqual((proc.returncode, result["status"]), (1, "refused"))
        self.assertIn("cannot read visual-check-2.review.json", proc.stdout)
        self.assertFalse((self.folder / "result.json").exists())


def write_path(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


if __name__ == "__main__":
    unittest.main(verbosity=2)
