#!/usr/bin/env python3
"""D11: the written standard, the sight test and the scoring packet (scripts/visual_check.py).

No browser is opened, no model is called and nothing goes online: render_page.main is always swapped
for a stand-in that draws flat pictures, and the receipts are written by the real write_review.py.
Every fixture is fictional and marked TEST-ONLY.
"""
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
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import render_page  # noqa: E402
import visual_check  # noqa: E402
import write_review  # noqa: E402

# The repository's shared folder, from the onboarding tree or the 999 tree.
SHARED = next((p / "shared-utils" for p in ROOT.parents
               if (p / "shared-utils" / "signature_launch").is_dir()), None)
STANDARD = json.loads((ROOT / "references" / "visual-standard.json").read_text(encoding="utf-8"))
LETTERS = json.loads(visual_check.LETTERS.read_text(encoding="utf-8"))
ALL = [x["id"] for x in STANDARD["lines"]]
SEVENTEEN = [x for x in ALL if x != "ad_match"]  # the lines of a page with no ad match brief
BUILDER, REVIEWER, OTHER = "sess-builder-1", "sess-reviewer-1", "sess-reviewer-2"
NO_SIGHT = "no model here can see pictures"
REASON = "In section 4 the heading and its picture line up and every word is easy to read."
PLAN = {"schema": "TEST-ONLY plan", "temperature": "cold"}
PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>TEST-ONLY</title></head>'
        "<body><main><h1>TEST-ONLY page</h1></main></body></html>\n")


def scores(value=9, lines=SEVENTEEN, **changed):
    return {**dict.fromkeys(lines, value), **changed}


def flat(path, width, height, colour=(20, 20, 40)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (width, height), colour).save(path)
    return path


class LookCase(unittest.TestCase):
    """A run folder of a design system 2 sales page that is built and has its conversion plan."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="d11-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run_dir = self.tmp / "run"
        self.flags, self.stage = (), "responsive-html"
        self.intake(design_system=2, page_kind="sales")
        self.write("conversion-plan.json", PLAN)
        self.write("responsive-html/index.html", PAGE)
        self.rendered = []
        patch = mock.patch.object(render_page, "main", self.fake_render)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, rel, data):
        path = self.run_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def intake(self, **data):
        return self.write("intake.json", data)

    def fake_render(self, argv):
        """render_page.main without a browser: one flat picture, one screen high for the open form."""
        html, out, width = Path(argv[0]), Path(argv[2]), int(argv[4])
        self.rendered.append((html.name, width, render_page.VIEWPORT_HEIGHT))
        tall = {390: 3000, 1440: 2000}[width]
        flat(out / f"{width}.png", width, render_page.VIEWPORT_HEIGHT if "open-form" in html.name else tall)
        return 0

    @contextlib.contextmanager
    def session(self, name):
        with mock.patch.dict(os.environ):
            for var in (*write_review.SESSION_ENV_VARS, write_review.REVIEWER_MODEL_ENV):
                os.environ.pop(var, None)
            if name:
                os.environ["OPENCLAW_SESSION_ID"] = name
            yield

    def cli(self, *args, session=None):
        out = io.StringIO()
        with self.session(session), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = visual_check.main([str(a) for a in args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    @property
    def folder(self):
        return self.run_dir / "private" / "visual-check" / self.stage

    @property
    def packet(self):
        return json.loads((self.folder / "packet.json").read_text(encoding="utf-8"))

    def make_packet(self, *extra):
        code, out = self.cli("packet", self.run_dir, *self.flags, "--builder-session", BUILDER, *extra)
        self.assertEqual(code, 0, out)
        return self.packet

    def refused_packet(self, *extra, flags=None):
        code, out = self.cli("packet", self.run_dir, *(self.flags if flags is None else flags),
                             "--builder-session", BUILDER, *extra)
        self.assertEqual(code, 1, out)
        return out

    def word(self):
        """The word read off the sight-test picture, dot by dot."""
        word = ""
        with Image.open(self.folder / "sight-test.png") as im:
            grey = im.convert("L")
        for i in range((grey.width // 18 - 3) // 6):
            rows = ["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                            for x in range(5)) for y in range(7)]
            word += next(letter for letter, shape in LETTERS.items() if shape == rows)
        return word

    def sight_test(self, *word, session=REVIEWER):
        return self.cli("sight-test", self.run_dir, *self.flags, *word, session=session)

    def see(self, session=REVIEWER):
        code, out = self.sight_test("--word", self.word(), session=session)
        self.assertEqual(code, 0, out)

    def receipt_path(self, number):
        return self.run_dir / "private" / "reviews" / self.stage / f"visual-check-{number}.review.json"

    def review(self, number, given=None, session=REVIEWER, author=BUILDER, auto=(), verdict="pass", ok=True):
        """One Review Receipt v2 written by the real scripts/write_review.py. A score may be (score, reason)."""
        given = {k: dict(zip(("score", "note"), v if isinstance(v, tuple) else (v, REASON)))
                 for k, v in (given or scores()).items()}
        argv = ["write_review.py", str(self.run_dir), self.stage, f"visual-check-{number}",
                "--artifact", f"private/visual-check/{self.stage}/packet.json", "--author-session", author,
                "--scores", json.dumps(given), "--verdict", verdict, "--automatic-failures", json.dumps(list(auto)),
                "--specific-defects", json.dumps([] if verdict == "pass" else ["the hero picture is soft"]),
                "--performed-check", "Opened every picture in the packet, phone and desktop.",
                "--next-current-artifact", "the look result of this page"]
        out = io.StringIO()
        with self.session(session), mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = write_review.main()
        self.assertEqual(code, 0 if ok else 1, out.getvalue())
        return out.getvalue()

    def edit_receipt(self, number, **changed):
        """A receipt changed by hand after write_review.py wrote it."""
        path = self.receipt_path(number)
        path.write_text(json.dumps({**json.loads(path.read_text()), **changed}), encoding="utf-8")

    def ready(self, first=None, second=None):
        """A packet, a passed sight test and two looks (all nines unless given)."""
        self.make_packet()
        self.see()
        self.review(1, first)
        self.review(2, second)

    def verify(self, status, *said):
        """Run verify, check its status, exit code and words, and return result.json."""
        code, out = self.cli("verify", self.run_dir, *self.flags, session=REVIEWER)
        result = json.loads((self.folder / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((result["status"], code), (status, 0 if status == "passed" else 1), out)
        for text in said:
            self.assertIn(text, out)
        return result


class WrittenStandardTest(unittest.TestCase):
    def test_a1_eighteen_lines_each_with_a_written_ten_eight_and_five(self):
        self.assertEqual(ALL, [
            "first_impression", "type", "spacing_alignment", "colour_contrast", "pictures", "depth_layering",
            "variety_one_family", "phone_design", "polish", "not_a_template",
            "promise_in_five_seconds", "first_button", "path_down", "offer_clear", "doubts_answered",
            "form_short_safe", "ad_match", "one_action"])
        self.assertEqual([x["number"] for x in STANDARD["lines"]], list(range(1, 19)))
        self.assertEqual([x["group"] for x in STANDARD["lines"]], ["design"] * 10 + ["conversion"] * 8)
        for line in STANDARD["lines"]:
            self.assertEqual(set(line["scores"]), {"10", "8", "5"}, line["id"])
            self.assertEqual(len(set(line["scores"].values())), 3, line["id"])
            for key, text in line["scores"].items():
                self.assertGreaterEqual(len(text.split()), 12, f"{line['id']} {key}")

    def test_a1_people_and_the_script_read_the_same_words(self):
        md = (ROOT / "references" / "visual-standard.md").read_text(encoding="utf-8")
        lines = [f"### {x['number']}. {x['name']} (`{x['id']}`)\n\n"
                 + "\n".join(f"- **{k}:** {x['scores'][k]}" for k in ("10", "8", "5")) for x in STANDARD["lines"]]
        for text in lines:
            self.assertIn(text, md)
        self.assertEqual(md.count("\n### "), 18)
        for fail in STANDARD["automatic_fails"]:
            self.assertIn(f"- **{fail['name']}** (`{fail['id']}`): {fail['means']}\n", md)
        self.assertIn("these: " + ", ".join(STANDARD["places"]) + ".", md)

    def test_the_bars_and_the_automatic_fails_are_the_specs(self):
        rule = STANDARD["pass_rule"]
        self.assertEqual((rule["each"], rule["average"], rule["spread"]), (8, 8.5, 1.5))
        self.assertEqual([x["id"] for x in STANDARD["automatic_fails"]], [
            "unreadable_text", "face_under_words", "broken_or_empty_picture", "no_button_first_phone_screen",
            "sideways_scroll", "private_labels_showing", "garbled_word"])


class SightTestTest(LookCase):
    def test_a2_a_wrong_or_missing_word_closes_the_packet_for_good(self):
        for word in (("--word", "QQQQQQ"), ("--word", ""), ()):
            with self.subTest(word=word):
                self.make_packet()
                code, out = self.sight_test(*word)
                self.assertEqual((code, out.splitlines()[0]), (1, NO_SIGHT))
                # Too late for the right word, and perfect receipts change nothing.
                code, out = self.sight_test("--word", self.word())
                self.assertEqual((code, out.splitlines()[0]), (1, NO_SIGHT))
                self.review(1)
                self.review(2)
                result = self.verify("no_sight", NO_SIGHT)
                self.assertEqual((result["averages"], result["counted"]), ({}, []))
        # Only a new packet, with a new word, opens the look again.
        self.ready()
        self.verify("passed")

    def test_a2_a_failure_after_a_pass_closes_the_packet_too(self):
        self.ready()
        self.verify("passed")
        self.assertEqual(self.sight_test("--word", "QQQQQQ", session=OTHER)[0], 1)
        self.verify("no_sight", NO_SIGHT)

    def test_a2_receipts_without_any_sight_test_are_not_accepted(self):
        self.make_packet()
        self.review(1)
        self.review(2)
        self.verify("no_sight", NO_SIGHT)

    def test_a2_each_reviewing_session_reads_the_word_before_it_scores(self):
        self.ready()
        self.review(2, session=OTHER)
        self.verify("refused", NO_SIGHT, "visual-check-2")
        self.see(OTHER)
        self.review(2, session=OTHER)
        self.verify("passed")
        self.edit_receipt(2, reviewed_at="2000-01-01T00:00:00+00:00")
        self.verify("refused", "before its session passed the sight test")

    def test_the_word_is_read_loosely_kept_only_as_a_hash_and_new_each_time(self):
        words = set()
        for _ in range(4):
            self.make_packet()
            words.add(self.word())
            self.assertNotIn(self.word(), (self.folder / "packet.json").read_text())
        self.assertGreater(len(words), 1)
        self.assertEqual(self.sight_test("--word", " ".join(self.word().lower()))[0], 0)
        self.assertNotIn(self.word(), (self.folder / "sight-test.json").read_text())

    def test_no_letter_stands_twice_in_a_row_and_two_tries_are_harder_to_guess_than_one_was(self):
        words = [visual_check.new_word() for _ in range(3000)]
        self.assertEqual([w for w in words if len(w) != 7 or any(a == b for a, b in zip(w, w[1:]))], [])
        self.assertEqual({x for w in words for x in w}, set(LETTERS))
        self.assertLess(2 / (13 * 12 ** 6), 1 / 13 ** 6)
        self.make_packet()
        self.assertEqual(len(self.word()), 7)

    def test_a_session_with_no_name_cannot_take_the_sight_test(self):
        self.make_packet()
        code, out = self.sight_test("--word", self.word(), session=None)
        self.assertEqual(code, 1)
        self.assertIn("reviewer session is unknown", out)
        self.see()  # the refusal did not use up the one try

    def test_letters_are_thirteen_different_five_by_seven_shapes(self):
        self.assertEqual(len(LETTERS), 13)
        self.assertEqual(len({tuple(rows) for rows in LETTERS.values()}), 13)
        for letter, rows in LETTERS.items():
            self.assertEqual((len(rows), {len(r) for r in rows}, set("".join(rows))), (7, {5}, {"0", "1"}), letter)


class ReviewerTest(LookCase):
    def test_a3_the_builders_own_session_does_not_pass(self):
        self.ready()
        self.see(BUILDER)  # it can see, and is refused all the same
        self.review(2, session=BUILDER)
        self.verify("refused", "the reviewer session is the builder session")
        self.edit_receipt(2, independent_review=True)
        self.verify("refused", "the reviewer session is the builder session")
        # A receipt that names somebody else as the author hides nothing: the packet knows the builder.
        self.review(2, session=BUILDER, author="sess-somebody-else")
        self.verify("refused", "the reviewer session is the builder session")

    def test_a3_the_session_that_closed_the_page_stage_does_not_pass(self):
        self.ready()
        self.write("private/receipts/responsive-html.json", {"author_session": REVIEWER})
        self.verify("refused", "the reviewer session is the builder session")

    def test_a3_an_unknown_session_on_either_side_does_not_pass(self):
        self.ready()
        self.review(2, session=None)  # write_review.py records UNKNOWN
        self.verify("refused", "the reviewer session is unknown")
        for unknown in ("UNKNOWN", "", None, "tbd"):
            self.review(2)
            self.edit_receipt(2, reviewer_session=unknown, independent_review=True)
            self.verify("refused", "the reviewer session is unknown")
            self.review(2)
            self.edit_receipt(2, author_session=unknown)
            self.verify("refused", "the builder session is unknown")
        self.review(2)
        self.edit_receipt(2, independent_review=False)
        self.verify("refused", "not marked an independent review")

    def test_a3_no_packet_without_a_known_builder(self):
        for session, flag in ((None, ()), ("UNKNOWN", ()), (None, ("--builder-session", "none"))):
            code, out = self.cli("packet", self.run_dir, *flag, session=session)
            self.assertEqual(code, 1)
            self.assertIn("the builder session is unknown", out)
        self.assertFalse(self.folder.exists())
        # Named by the page stage's receipt, else the running session, else the flag.
        self.write("private/receipts/responsive-html.json", {"author_session": "sess-from-receipt"})
        for session, flag, builder in ((None, (), "sess-from-receipt"), ("sess-from-env", (), "sess-from-env"),
                                       ("sess-from-env", ("--builder-session", BUILDER), BUILDER)):
            self.assertEqual(self.cli("packet", self.run_dir, *flag, session=session)[0], 0)
            self.assertEqual(self.packet["builder_session"], builder)


class PassRuleTest(LookCase):
    def test_a4_one_line_at_seven_fails_in_either_look(self):
        for number in (1, 2):
            with self.subTest(look=number):
                self.ready()
                self.review(number, scores(10, polish=7))
                result = self.verify("failed", "polish is 7, needs 8", REASON)
                self.assertEqual([(x["look"], x["line"], x["score"]) for x in result["failing_lines"]],
                                 [(number, "polish", 7)])

    def test_a4_an_average_of_eight_point_four_fails_and_eight_point_five_passes(self):
        self.ready(scores(8.4), scores(8.5))
        result = self.verify("failed", "look 1: the average is 8.4, needs 8.5")
        self.assertEqual(result["failing_lines"], [])
        self.review(1, scores(8.5))
        self.assertEqual(self.verify("passed")["averages"], {"1": 8.5, "2": 8.5})

    def test_a4_an_average_just_under_eight_point_five_fails_and_never_reads_eight_point_five(self):
        mark = STANDARD["pass_rule"]["average"]
        for value in (8.49995, 8.4999999):
            with self.subTest(value=value):
                self.ready(scores(value), scores(value))
                result = self.verify("failed", "look 1: the average is 8.4999, needs 8.5",
                                     "look 2: the average is 8.4999, needs 8.5")
                self.assertEqual((result["averages"]["1"], result["averages"]["2"]), (8.4999, 8.4999))
                self.assertLess(result["averages"]["1"], mark)
        for value in (8.5, 8.50001):
            with self.subTest(value=value):
                self.ready(scores(value), scores(value))
                result = self.verify("passed")
                self.assertGreaterEqual(result["averages"]["1"], mark)

    def next_round(self, *lines):
        """Keep this round's result and make the packet of the next one, as visual_repair.py does."""
        number = len(list(self.folder.glob("round-*.json"))) + 1
        kept = {p.name: p.read_text() for p in self.folder.glob("round-*.json")}
        kept[f"round-{number}.json"] = (self.folder / "result.json").read_text()
        packet = self.make_packet()
        for name, text in kept.items():
            (self.folder / name).write_text(text)
        (self.folder / "packet.json").write_text(json.dumps({**packet, "lines_to_score": list(lines)}))
        self.see()

    def test_a_page_repaired_to_eight_passes_on_the_average_of_all_its_lines(self):
        self.ready(scores(polish=6), scores(8.6, polish=5))
        self.verify("failed", "polish is 6", "polish is 5")
        self.next_round("polish")
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        result = self.verify("passed")
        # Sixteen kept lines and the new 8, each look with its own scores.
        self.assertEqual(result["averages"], {"1": round((16 * 9 + 8) / 17, 4), "2": round((16 * 8.6 + 8) / 17, 4)})
        self.assertEqual(set(result["scores"]["1"]), set(SEVENTEEN))
        # A second verify, after the round was kept too, says the same.
        shutil.copy(self.folder / "result.json", self.folder / "round-2.json")
        self.assertEqual(self.verify("passed")["averages"], result["averages"])

    def test_the_whole_average_must_still_reach_eight_point_five(self):
        self.ready(scores(8.5, polish=6), scores(8.5, polish=6))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(9, ["polish"]))
        result = self.verify("failed", "look 1: the average is 8.4706, needs 8.5")
        self.assertEqual((result["failing_lines"], len(result["reasons"])), ([], 1))

    def test_a_line_under_eight_still_fails_however_high_the_whole_average_is(self):
        self.ready(scores(10, polish=5), scores(10, polish=5))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(7.9, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        self.assertGreater(self.verify("failed", "polish is 7.9, needs 8")["averages"]["1"], 9.8)

    def test_a_kept_line_under_eight_fails_too(self):
        self.ready(scores(10, polish=5, type=5), scores(10))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(9, ["polish"]))
        self.review(2, scores(9, ["polish"]))
        self.verify("failed", "type is 5, needs 8: scored in an earlier round")

    def test_a_lower_new_score_replaces_the_higher_old_one_in_every_later_round(self):
        # An unreadable text sends colour_contrast back although it had a 10.
        self.ready(scores(8.5, colour_contrast=10), scores(8.5, colour_contrast=10))
        self.review(1, scores(8.5, colour_contrast=10), auto=["unreadable_text"], verdict="fail")
        self.verify("failed")
        self.next_round("colour_contrast")
        self.review(1, scores(8, ["colour_contrast"]))
        self.review(2, scores(8, ["colour_contrast"]), auto=["garbled_word"], verdict="fail")
        result = self.verify("failed", "look 1: the average is 8.4706", "automatic fail: garbled_word")
        self.assertEqual(result["scores"]["1"]["colour_contrast"], 8)
        # Round 3 starts from round 2's scores, never from round 1's.
        self.next_round("polish")
        self.review(1, scores(8.5, ["polish"]))
        self.review(2, scores(8.5, ["polish"]))
        self.assertEqual(self.verify("failed", "the average is 8.4706")["scores"]["1"]["colour_contrast"], 8)

    def test_an_automatic_fail_still_fails_a_repaired_page(self):
        self.ready(scores(10, polish=5), scores(10))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(10, ["polish"]))
        self.review(2, scores(10, ["polish"]), auto=["garbled_word"])
        self.verify("failed", "look 2: automatic fail: garbled_word")

    def test_a_look_that_did_not_count_starts_from_the_one_that_did(self):
        self.ready(scores(9.8), scores(8))
        self.review(3, scores(8.6, polish=7))
        self.assertEqual(self.verify("failed", "look 3: polish is 7")["counted"], [3])
        self.next_round("polish")
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        whole = round((16 * 8.6 + 8) / 17, 4)
        self.assertEqual(self.verify("passed")["averages"], {"1": whole, "2": whole})

    def test_a_third_look_in_a_later_round_starts_from_the_lowest_counted_score(self):
        self.ready(scores(10, polish=5), scores(8.5, polish=5))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(10, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        self.verify("third_look_needed", "write visual-check-3")
        self.review(3, scores(9, ["polish"]))
        result = self.verify("passed")
        self.assertEqual((result["counted"], result["averages"]["3"]), ([3], round((16 * 8.5 + 9) / 17, 4)))

    def test_one_harsh_look_at_a_repaired_line_asks_for_a_third_look(self):
        # Look 2 kept lower scores, so the middle of the new scores and of the whole averages differ.
        for new, counted, status in (((4, 9, 8), 3, "passed"), ((9, 4, 7), 3, "failed"), ((4, 8, 8.5), 2, "passed")):
            with self.subTest(new=new):
                self.ready(scores(10, polish=6), scores(8.6, polish=6))
                self.verify("failed")
                self.next_round("polish")
                self.review(1, scores(new[0], ["polish"]))
                self.review(2, scores(new[1], ["polish"]))
                self.verify("third_look_needed", f"scored in this round are {new[0]} and {new[1]}, more than 1.5")
                self.review(3, scores(new[2], ["polish"]))
                self.assertEqual(self.verify(status)["counted"], [counted])

    def test_two_looks_one_point_five_apart_on_a_repaired_line_need_no_third(self):
        self.ready(scores(polish=6), scores(polish=6))
        self.verify("failed")
        self.next_round("polish")
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(9.5, ["polish"]))
        self.assertEqual(self.verify("passed")["counted"], [1, 2])

    def test_some_lines_without_an_earlier_round_are_never_a_pass(self):
        self.ready()
        self.verify("passed")
        for old in (None, {}, {"counted": [1], "scores": {"1": {"polish": 9}}}):
            self.next_round("polish")
            for path in self.folder.glob("round-*.json"):
                path.unlink()
            if old is not None:
                (self.folder / "round-1.json").write_text(json.dumps(old))
            self.review(1, scores(10, ["polish"]))
            self.review(2, scores(10, ["polish"]))
            self.verify("refused", "no earlier round holds the scores of the others")

    def test_the_earlier_round_a_packet_names_is_bound_by_its_exact_digest(self):
        import hashlib
        import types
        import visual_repair
        self.ready(scores(polish=6), scores(polish=6))
        self.verify("failed")
        shutil.copy(self.folder / "result.json", self.folder / "round-1.json")
        # The repair loop's own make_packet writes the bound round into the next packet.
        args = types.SimpleNamespace(look_only=False, picture=[], builder_session=BUILDER)
        packet = visual_repair.make_packet(self.run_dir, self.stage, [], args, ["polish"])
        self.assertEqual(packet["prior_round"],
                         {"file": "round-1.json",
                          "sha256": hashlib.sha256((self.folder / "round-1.json").read_bytes()).hexdigest()})
        self.see()
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        self.verify("passed")
        # A round changed after the packet bound it is refused, never its marks carried on.
        shutil.copy(self.folder / "result.json", self.folder / "round-2.json")
        args = types.SimpleNamespace(look_only=False, picture=[], builder_session=BUILDER)
        packet = visual_repair.make_packet(self.run_dir, self.stage, [], args, ["polish"])
        self.assertEqual(packet["prior_round"]["file"], "round-2.json")
        old = json.loads((self.folder / "round-2.json").read_text())
        old["scores"]["1"]["polish"] = 10
        (self.folder / "round-2.json").write_text(json.dumps(old))
        self.see()
        self.review(1, scores(8, ["polish"]))
        self.review(2, scores(8, ["polish"]))
        self.verify("refused", "the earlier round this packet names is missing or changed")

    def test_a4_any_one_automatic_fail_fails(self):
        self.ready(scores(10), scores(10))
        for fail in STANDARD["automatic_fails"]:
            for number in (1, 2):
                self.review(number, scores(10), auto=[fail["id"]])
                result = self.verify("failed", "automatic fail: " + fail["id"])
                self.assertEqual(result["automatic_fails"], [{"look": number, "fail": fail["id"]}])
                self.review(number, scores(10))
        self.verify("passed")

    def test_a_fail_verdict_is_never_turned_into_a_pass(self):
        self.ready()
        self.review(2, verdict="fail")
        self.verify("failed", "the reviewer's verdict is fail: the hero picture is soft")

    def test_a5_only_a_spread_over_one_point_five_demands_a_third_look(self):
        for first, second, status in ((9.5, 8, "failed"), (9.3, 7.8, "failed"), (9.6, 8, "third_look_needed"),
                                      (8, 9.6, "third_look_needed")):
            with self.subTest(first=first, second=second):
                self.ready(scores(first), scores(second))
                self.verify(status, *(["write visual-check-3"] if status == "third_look_needed" else []))

    def test_a5_the_middle_one_of_three_counts(self):
        self.ready(scores(9.8), scores(8))
        for third, counted, status in ((8.6, 3, "passed"), (9.9, 1, "passed"), (7, 2, "failed"), (8.4, 3, "failed")):
            with self.subTest(third=third):
                self.review(3, scores(third))
                result = self.verify(status)
                self.assertEqual((result["counted"], result["failing_lines"]), ([counted], []))
        # An automatic fail is something seen: it counts from the look that is not the middle one too.
        self.review(3, scores(8.6))
        self.review(1, scores(9.8), auto=["garbled_word"])
        self.verify("failed", "look 1: automatic fail: garbled_word")

    def test_a5_the_third_look_meets_the_same_demands_and_is_not_used_unasked(self):
        self.ready(scores(9.8), scores(8))
        self.review(3, scores(9), session=OTHER)
        self.verify("refused", "visual-check-3", NO_SIGHT)
        self.review(2, scores(9))
        self.assertEqual(self.verify("passed")["counted"], [1, 2])

    @unittest.skipUnless(SHARED and (SHARED / "page_qc.py").is_file(), "shared-utils/page_qc.py is not in this tree")
    def test_a5_is_the_guard_of_shared_page_qc(self):
        with mock.patch.object(sys, "path", [str(SHARED), *sys.path]):
            import page_qc
        self.assertEqual(STANDARD["pass_rule"]["spread"], page_qc.DETERMINISM_SPREAD)
        for given in ((9.8, 8, 8.6), (9.8, 8, 9.9), (9.8, 8, 7)):
            self.ready(scores(given[0]), scores(given[1]))
            self.review(3, scores(given[2]))
            code, _ = self.cli("verify", self.run_dir)
            result = json.loads((self.folder / "result.json").read_text())
            judged = iter(given)
            shared = page_qc._score_via_judge("S1", {}, lambda *_: {"score": next(judged), "reasoning": "x"})
            self.assertEqual(result["averages"][str(result["counted"][0])], shared["score"])

    def test_a6_a_reason_under_forty_characters_is_refused(self):
        self.ready()
        short = "Section 4 looks good, clean and bright."
        self.assertEqual(len(short), 39)
        self.assertIn("39 characters", self.review(2, scores(polish=(9, short)), ok=False))  # not even written
        for note in (short, "Section 4 is good." + " " * 40, "", None):
            self.review(2)
            criteria = json.loads(self.receipt_path(2).read_text())["criteria"]
            self.edit_receipt(2, criteria={**criteria, "polish": {"score": 9, "note": note}})
            self.verify("refused", "visual-check-2: polish: its reason is", "40 are needed")
        self.review(2, scores(polish=(9, short + ".")))
        self.verify("passed")

    def test_a6_a_reason_that_names_no_place_on_the_page_is_refused(self):
        self.ready()
        for note, ok in (
                ("The whole thing feels calm and well made and the colours are strong.", False),
                ("Partly crowded, and in this section the words are a little too close.", False),
                ("Sections 4 and 5 line up and the sizes of the type are clearly different.", True),
                ("Section 2A has the best picture of all, sharp and cropped on the face.", True),
                ("In part 2 the founder's words sit in one clean and readable block.", True),
                ("On the first phone screen the button is the strongest shape by far.", True),
                ("The top-of-page sun picture and the hand-written notes set a scene of their own.", True),
                ("The MIDDLE\u2010of\u2010page picture and the hand-written notes set a scene of their own.", True),
                ("At the bottom of page the hand-written notes set a scene of their own again.", True),
                ("The top-notch look of the paper and the notes is one of a kind for this trade.", False),
                ("The Footer repeats the address twice and looks a little untidy there.", True)):
            with self.subTest(note=note):
                self.review(2, scores(offer_clear=(9, note)))
                self.verify("passed" if ok else "refused",
                            *([] if ok else ["offer_clear: its reason names no place on the page"]))

    def test_scores_outside_the_scale_or_for_other_lines_are_refused(self):
        self.ready()
        criteria = json.loads(self.receipt_path(2).read_text())["criteria"]
        for bad in (10.5, -1, float("nan"), "9", True, None):
            self.edit_receipt(2, criteria={**criteria, "polish": {"score": bad, "note": REASON}})
            self.verify("refused", "is not a score from 0 to 10")
        self.review(2, {k: v for k, v in scores().items() if k != "one_action"})
        self.verify("refused", "missing: one_action")
        self.edit_receipt(2, criteria={**criteria, "ad_match": {"score": 9, "note": REASON}})
        self.verify("refused", "not asked for: ad_match")

    def test_a_line_too_many_is_sent_back_to_the_reviewer_that_scored_it(self):
        """It ended a whole install as failed: every asked line was scored, and ad_match too."""
        self.ready()
        self.receipt_path(2).unlink()
        said = self.review(2, scores(ad_match=9), ok=False)
        self.assertIn("it must score exactly the packet's lines; missing: none; not asked for: ad_match", said)
        self.assertFalse(self.receipt_path(2).exists(), "nothing is written, so no score is kept")
        self.verify("refused", "visual-check-2 is missing")
        self.review(2, scores(8.6))
        self.assertEqual(self.verify("passed")["averages"], {"1": 9, "2": 8.6})
        # A line that is missing is never asked for again, with a line too many beside it or without.
        for given in ({}, {"ad_match": 9}):
            self.review(2, {k: v for k, v in scores(**given).items() if k != "one_action"})
            self.verify("refused", "missing: one_action")

    def test_a_receipt_without_its_list_of_automatic_failures_says_so(self):
        self.ready()
        receipt = json.loads(self.receipt_path(2).read_text())
        for missing in (None, "none"):
            with self.subTest(automatic_failures=missing):
                data = {k: v for k, v in receipt.items() if k != "automatic_failures"}
                if missing is not None:
                    data["automatic_failures"] = missing
                self.receipt_path(2).write_text(json.dumps(data), encoding="utf-8")
                code, out = self.cli("verify", self.run_dir, session=REVIEWER)
                result = json.loads((self.folder / "result.json").read_text(encoding="utf-8"))
                self.assertEqual((result["status"], code), ("refused", 1), out)
                self.assertIn("visual-check-2: the model left out its list of automatic failures", out)
                self.assertNotIn("not a complete Review Receipt", out)
        self.receipt_path(2).write_text(json.dumps(receipt), encoding="utf-8")
        self.verify("passed")
        # A line really not scored keeps its old reason.
        self.review(2, {k: v for k, v in scores().items() if k != "one_action"})
        self.verify("refused", "visual-check-2: it must score exactly the packet's lines; missing: one_action")

    def test_missing_and_broken_receipts_never_leave_an_old_pass(self):
        self.make_packet()
        self.see()
        self.verify("refused", "visual-check-1 is missing", "visual-check-2 is missing")
        self.ready()
        self.verify("passed")
        self.receipt_path(2).write_text("{not json")
        code, out = self.cli("verify", self.run_dir)
        self.assertEqual(code, 1)
        self.assertIn("cannot read visual-check-2.review.json", out)
        self.assertFalse((self.folder / "result.json").exists())


class PinnedPicturesTest(LookCase):
    def test_a7_every_picture_must_still_be_the_one_that_was_looked_at(self):
        self.ready()
        self.verify("passed")
        for item in [*self.packet["pictures"], self.packet["page"]]:
            with self.subTest(path=item["path"]):
                path = self.run_dir / item["path"]
                kept = path.read_bytes()
                path.write_bytes(kept + b"\0")
                self.verify("refused", item["path"] + " is not the file that was looked at")
                path.unlink()
                self.verify("refused", item["path"] + " is gone")
                path.write_bytes(kept)
        self.verify("passed")

    def test_a7_a_sight_test_picture_replaced_after_the_sight_test_is_refused(self):
        self.ready()
        self.verify("passed")
        flat(self.folder / "sight-test.png", 1440, 900)
        self.verify("refused", "sight-test.png is not the file that was looked at")

    def test_a7_a_sight_test_picture_removed_after_the_sight_test_is_refused(self):
        self.ready()
        self.verify("passed")
        (self.folder / "sight-test.png").unlink()
        self.verify("refused", "sight-test.png is gone")

    def test_a7_a_receipt_counts_for_its_own_packet_only(self):
        self.ready()
        self.make_packet()  # the same page, pictured again
        self.see()
        self.verify("refused", "visual-check-1 was not written for this packet")
        self.ready()
        packet = self.packet
        packet["pictures"][0]["sha256"] = "0" * 64  # a packet changed by hand
        self.write("private/visual-check/responsive-html/packet.json", packet)
        self.verify("no_sight")

    def test_a_changed_standard_or_a_late_ad_brief_asks_for_a_new_look(self):
        self.ready()
        moved = self.write("standard.json", {**STANDARD, "purpose": "changed"})
        with mock.patch.object(visual_check, "STANDARD", moved):
            self.verify("refused", "the written standard changed")
        self.intake(design_system=2, page_kind="sales", ad_match={"promise": "TEST-ONLY promise"})
        self.verify("refused", "ad match brief this packet does not hold")


class LookOnlyTest(LookCase):
    def setUp(self):
        super().setUp()
        flat(self.run_dir / "phone.png", 390, 4000)
        flat(self.run_dir / "desktop.png", 1440, 3000)
        self.named = ("--picture", "full-390=phone.png", "--picture", "full-1440=desktop.png")

    def test_a8_without_look_only_a_design_system_1_run_is_not_applicable(self):
        for data in ({}, {"design_system": 1}, {"design_system": "1"}, None):
            if data is None:
                (self.run_dir / "intake.json").unlink()
            else:
                self.intake(page_kind="sales", **data)
            before = sorted(self.run_dir.rglob("*"))
            for command in ("packet", "sight-test", "verify"):
                for flags in ((), ("--live",)):
                    code, out = self.cli(command, self.run_dir, *flags)
                    self.assertEqual(code, 0)
                    self.assertTrue(out.startswith("not applicable"), out)
            self.assertEqual(sorted(self.run_dir.rglob("*")), before)
        self.intake(design_system=3)
        self.assertEqual(self.cli("verify", self.run_dir)[0], 1)

    def test_a8_look_only_scores_a_page_of_any_design_system_from_its_pictures(self):
        self.flags, self.stage = ("--look-only",), "look-only"
        (self.run_dir / "conversion-plan.json").unlink()
        shutil.rmtree(self.run_dir / "responsive-html")
        for data in ({"design_system": 1}, {"design_system": 2}, {"page_kind": "upsell"}, None):
            with self.subTest(intake=data):
                if data is None:
                    (self.run_dir / "intake.json").unlink()
                else:
                    self.intake(**data)
                packet = self.make_packet(*self.named)
                self.assertEqual((packet["lines_to_score"], packet["standard"]), (SEVENTEEN, STANDARD))
                self.assertIn("--look-only", packet["steps"][1])
                self.see()
                self.review(1)
                self.review(2, scores(polish=7))
                self.verify("failed", "polish is 7")
                self.review(2)
                self.verify("passed")
        self.assertEqual(self.rendered, [])
        # With an ad match brief all eighteen lines are scored.
        self.assertEqual(self.make_packet(*self.named, "--ad-match",
                                          self.write("ad.json", {"promise": "TEST-ONLY"}))["lines_to_score"], ALL)

    def test_a8_look_only_takes_real_pictures_of_the_right_width_from_the_folder(self):
        self.flags, self.stage = ("--look-only",), "look-only"
        self.make_packet(*self.named)
        kept = (self.folder / "packet.json").read_bytes()
        outside = flat(self.tmp / "outside.png", 1440, 900)
        self.write("text.png", "not a picture")
        for pictures, said in ((("full-390=phone.png",), "--picture full-1440=PATH"),
                               (("full-390=phone.png", f"full-1440={outside}"), "is not inside the run folder"),
                               (("full-390=phone.png", "full-1440=text.png"), "is not a picture"),
                               (("full-390=phone.png", "full-1440=gone.png"), "is missing"),
                               (("full-390=desktop.png", "full-1440=phone.png"), "must be 390 px"),
                               (("full-768=phone.png",), "is not taken here"),
                               ((f"full-390={self.folder / 'sight-test.png'}",), "move it")):
            with self.subTest(pictures=pictures):
                self.assertIn(said, self.refused_packet(*(a for p in pictures for a in ("--picture", p))))
                self.assertEqual((self.folder / "packet.json").read_bytes(), kept)  # the packet in hand stays
        flat(self.run_dir / "phone.png", 780, 8000)  # a phone picture at double sharpness
        first = self.make_packet(*self.named)["pictures"][0]
        self.assertEqual((first["role"], first["width"], first["height"]), ("first-390", 780, 1688))


class PacketTest(LookCase):
    def shapes(self):
        return [(p["role"], p["width"], p["height"]) for p in self.packet["pictures"]]

    def test_packet_gathers_the_pictures_the_standard_the_plan_and_the_steps(self):
        packet = self.make_packet()
        self.assertEqual(self.shapes(), [
            ("first-390", 390, 844), ("full-390", 390, 3000), ("full-390-part-01", 390, 1688),
            ("full-390-part-02", 390, 1312), ("first-1440", 1440, 900), ("full-1440", 1440, 2000),
            ("full-1440-part-01", 1440, 1800), ("full-1440-part-02", 1440, 200)])
        self.assertEqual(self.rendered, [("index.html", 390, 844), ("index.html", 1440, 900)])
        self.assertEqual(render_page.VIEWPORT_HEIGHT, 1000)  # put back for the next caller
        self.assertEqual((packet["conversion_plan"], packet["ad_match"], packet["standard"]), (PLAN, None, STANDARD))
        self.assertEqual((packet["lines_to_score"], packet["builder_session"]), (SEVENTEEN, BUILDER))
        self.assertIn("--artifact private/visual-check/responsive-html/packet.json", " ".join(packet["steps"]))
        self.assertIn("not pictured", packet["open_form"])

    def test_an_ad_match_brief_brings_line_seventeen(self):
        brief = {"promise": "TEST-ONLY promise"}
        path = self.write("ad.json", brief)
        self.assertEqual(self.make_packet("--ad-match", path)["ad_match"], brief)
        for recorded in (brief, "ad.json"):
            self.intake(design_system=2, page_kind="sales", ad_match=recorded)
            packet = self.make_packet()
            self.assertEqual((packet["ad_match"], packet["lines_to_score"]), (brief, ALL))
        self.see()
        self.review(1, scores(lines=ALL))
        self.review(2)
        self.verify("refused", "missing: ad_match")
        self.review(2, scores(lines=ALL))
        self.verify("passed")

    def test_a_design_system_2_page_is_looked_at_with_its_conversion_plan(self):
        (self.run_dir / "conversion-plan.json").unlink()
        self.assertIn("conversion-plan.json is missing", self.refused_packet())
        other = self.write("plans/other.json", {"temperature": "warm"})
        self.assertEqual(self.make_packet("--conversion-plan", other)["conversion_plan"], {"temperature": "warm"})

    @unittest.skipUnless(SHARED, "the shared design folder is not in this tree")
    def test_the_shared_popup_is_pictured_open(self):
        path = SHARED / "signature_launch" / "design" / "interest_popup" / "interest_popup.py"
        spec = importlib.util.spec_from_file_location("d11_interest_popup", path)
        popup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(popup)
        page = PAGE.replace("</main>", "</main>" + popup.render_interest_popup({"heading": "TEST-ONLY form"}))
        self.write("responsive-html/index.html", page)
        self.intake(design_system=2, page_kind="opt_in")
        self.assertIn("form-390 and form-1440", self.make_packet()["open_form"])
        self.assertEqual(self.shapes()[-2:], [("form-390", 390, 844), ("form-1440", 1440, 900)])
        self.assertEqual(self.rendered[2:], [("open-form.html", 390, 844), ("open-form.html", 1440, 900)])
        opened = (self.folder / "open-form.html").read_text(encoding="utf-8")
        self.assertIn('id="sl-interest-overlay" data-state="closed">', opened)
        self.assertIn('id="sl-interest-error" role="alert" hidden>', opened)  # only the overlay is opened
        self.assertTrue(opened.startswith('<!doctype html><html lang="en"><head><base href="file://'), opened[:90])
        self.assertEqual((self.run_dir / "responsive-html" / "index.html").read_text(encoding="utf-8"), page)

    def test_a_page_whose_buttons_open_a_form_needs_the_open_form_pictured(self):
        self.intake(design_system=2, page_kind="opt_in")
        self.assertIn("the open form is not pictured", self.refused_packet())
        flat(self.run_dir / "form-phone.png", 390, 844)
        flat(self.run_dir / "form-desktop.png", 1440, 900)
        self.make_packet("--picture", "form-390=form-phone.png", "--picture", "form-1440=form-desktop.png")
        self.assertEqual(self.shapes()[-2:], [("form-390", 390, 844), ("form-1440", 1440, 900)])

    def test_the_open_form_is_shown_as_its_first_screen_however_tall_the_page_is(self):
        self.intake(design_system=2, page_kind="opt_in")
        for name, width, height in (("form-phone.png", 780, 43728), ("form-desktop.png", 1440, 900)):
            flat(self.run_dir / name, width, height)
        with Image.open(self.run_dir / "form-phone.png") as im:  # the form's own screen is another colour than the page below it
            im.paste((200, 30, 30), (0, 0, 780, 1688))
            im.save(self.run_dir / "form-phone.png")
        self.make_packet("--picture", "form-390=form-phone.png", "--picture", "form-1440=form-desktop.png")
        self.assertEqual(self.shapes()[-2:], [("form-390", 780, 1688), ("form-1440", 1440, 900)])
        with Image.open(self.run_dir / self.packet["pictures"][-2]["path"]) as im:
            self.assertEqual(im.getcolors(), [(780 * 1688, (200, 30, 30))])
        self.assertEqual([p["cut_from"] for p in self.packet["pictures"][-2:]],
                         [write_review.sha256_file(self.run_dir / name) for name in ("form-phone.png", "form-desktop.png")])

    def test_no_page_or_no_render_means_no_packet_and_no_pass(self):
        with mock.patch.object(render_page, "main", return_value=2):
            self.assertIn("could not picture index.html at 390 px", self.refused_packet())
        self.assertFalse((self.folder / "packet.json").exists())
        (self.run_dir / "responsive-html" / "index.html").unlink()
        self.assertIn("there is no built page to picture", self.refused_packet())
        code, out = self.cli("verify", self.run_dir)
        self.assertEqual(code, 1)
        self.assertIn("there is no packet for this look", out)

    def test_live_looks_at_the_two_live_pictures(self):
        self.flags, self.stage = ("--live",), "ghl-install-test"
        self.assertIn("mobile.png is missing", self.refused_packet())
        phone = flat(self.run_dir / "ghl-install-test" / "evidence" / "mobile.png", 390, 1000)
        flat(self.run_dir / "ghl-install-test" / "evidence" / "desktop.png", 1440, 1000)
        self.assertIn("takes no --picture", self.refused_packet("--picture", "full-390=x.png"))
        packet = self.make_packet()
        self.assertEqual((packet["page"], self.rendered), (None, []))
        self.assertIn("ghl-install-test/evidence/mobile.png", [p["path"] for p in packet["pictures"]])
        self.see()
        self.review(1)
        self.review(2)
        self.verify("passed")
        flat(phone, 390, 1000, (200, 0, 0))
        self.verify("refused", "mobile.png is not the file that was looked at")


class CommandLineTest(LookCase):
    def test_the_command_runs_as_callers_call_it(self):
        def call(*args):
            env = {k: v for k, v in os.environ.items() if k not in write_review.SESSION_ENV_VARS}
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "visual_check.py"), *map(str, args)],
                                  text=True, capture_output=True, env=env)
        proc = call("verify", self.run_dir)
        self.assertEqual(proc.returncode, 1, proc.stderr)  # design system 2 with nothing looked at
        self.assertIn("run visual_check.py packet first", proc.stdout)
        self.intake(design_system=1)
        proc = call("verify", self.run_dir)
        self.assertEqual((proc.returncode, proc.stdout[:14]), (0, "not applicable"), proc.stderr)
        self.assertEqual(call("verify", self.tmp / "absent").returncode, 2)
        self.assertEqual(call("verify", self.run_dir, "--look-only", "--live").returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
