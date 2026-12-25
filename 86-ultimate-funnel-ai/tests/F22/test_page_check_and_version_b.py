"""F22-A2, page.check and page.build_version_b."""
import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import skill71  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SKILL71 = REPO / "71-blackceo-signature-page"
CONVERSION = REPO / "shared-utils/signature_launch/design/conversion"
SHARED_SUPPORT = REPO / "shared-utils" / "signature_launch" / "design" / "version_b" / "tests" / "support.py"
WORDS_FILES = ("copy/copy-manifest.json", "copy/public-copy.md", "conversion-plan.json", "image-map-upload/image-map.json",
               "image-map.json")


def out_of_date(run_dir):
    """What Skill 71's own conversion_check.py says changed in the run since its plan was written."""
    with mock.patch.object(sys, "path", [str(CONVERSION), *sys.path]):
        import conversion_check
    plan, intake = (json.loads((Path(run_dir) / name).read_text(encoding="utf-8")) for name in ("conversion-plan.json", "intake.json"))
    return conversion_check.stale(plan, Path(run_dir), intake)


def words_in(folder):
    """What each words file of a run folder holds; None for one that is not there."""
    return {rel: (Path(folder) / rel).read_bytes() if (Path(folder) / rel).is_file() else None for rel in WORDS_FILES}


def page_check(r, **changes):
    command = rig.fresh_command("page.check")
    command["inputs"].update(changes)
    return r.adapter.handle(command)


def version_b(r, **changes):
    command = rig.fresh_command("page.build_version_b")
    command["inputs"].update(changes)
    return r.adapter.handle(command)


def write_words(r, *, page_key="solo", changes=None, approved=None):
    if changes is not None:
        r.host.keep_file(rig.CLIENT, rig.RUN, f"page/{page_key}/version-b-changes.json",
                         json.dumps(changes).encode("utf-8"))
    if approved is not None:
        r.host.keep_file(rig.CLIENT, rig.RUN, f"page/{page_key}/version-b-approved-copy.md",
                         approved.encode("utf-8"))


class TestPageCheck(unittest.TestCase):
    def test_a_stored_revision_passes_and_its_look_is_reported(self):
        r = rig.Rig(self)
        result = page_check(r)
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertTrue(details["passed"])
        self.assertEqual([], details["failing_lines"])
        self.assertEqual("passed", details["look_receipt"]["status"])
        self.assertEqual((1, "A"), (details["revision"], details["version"]))
        records.check("result", result)

    def test_the_checks_of_a_revision_are_kept_for_the_owner_and_read_again_after_a_new_check(self):
        r = rig.Rig(self)
        names = ["Page check", "Measured design check", "Conversion check", "Promise check"]

        def kept():
            return r.store.get(rig.CLIENT, "page_checks", f"{rig.RUN}:solo:A:r1")

        page_check(r)
        first = kept()
        self.assertEqual([{"check_name": name, "passed": True, "detail": None} for name in names],
                         first["body"]["measured_checks"])
        page_check(r, with_look=False)
        self.assertEqual(first, kept(), "the same answer is not stored twice")
        r.host.check_failures = {"validate_design.py": (1, "FAIL: section 2 body text contrast is 2.0 to 1")}
        page_check(r)
        self.assertEqual([True, False, True, True], [c["passed"] for c in kept()["body"]["measured_checks"]])
        self.assertIn("contrast is 2.0 to 1", kept()["body"]["measured_checks"][1]["detail"])

    def test_a_page_whose_file_is_gone_is_told_in_plain_words_and_built_again(self):
        r = rig.Rig(self)
        fetched = r.adapter._fetch
        r.adapter._fetch = lambda client, run, path: None if path.endswith(".html") else fetched(client, run, path)
        result = page_check(r)
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual("This page is not there yet: the work on it was cut off before its files were kept, so it counts as not built.", result["message"])
        self.assertIn("Build the page again", result["recovery_action"])

    def test_a_scripts_folder_path_and_the_name_of_our_own_step_stay_in_the_details(self):
        r = rig.Rig(self)
        said = "the look refused: runs/client-a/run-1/look/packet.json is not there"

        def refuses(*_given, **_more):
            raise skill71.SkillRefused("the look", ["runs/client-a/run-1/look/packet.json is not there"], 1)
        r.adapter._handlers["page.check"] = refuses
        result = page_check(r)
        self.assertEqual(("A file of the page is not there", said), (result["message"], result["details"]["full_text"]))
        records.check("result", result)

    def test_without_a_look_no_receipt_is_reported(self):
        r = rig.Rig(self)
        result = page_check(r, with_look=False)
        self.assertEqual("done", result["state"])
        self.assertTrue(result["details"]["passed"])
        self.assertIsNone(result["details"]["look_receipt"])
        self.assertEqual([], r.called("visual_repair.py"))

    def test_a_failing_check_is_named_in_failing_lines(self):
        r = rig.Rig(self, check_failures={"validate_design.py": (1, "FAIL: section 2 body text contrast is 2.0 to 1")})
        result = page_check(r, with_look=False)
        self.assertEqual("done", result["state"])
        self.assertFalse(result["details"]["passed"])
        self.assertIn("validate_design.py: FAIL: section 2 body text contrast is 2.0 to 1", result["details"]["failing_lines"])

    def test_a_promise_mismatch_fails_the_check(self):
        html = rig.FIXTURE_HTML.replace('href="#signup">Register</a>', 'href="#signup">Buy now</a>')
        r = rig.Rig(self, html=html)
        result = page_check(r, with_look=False)
        self.assertEqual("done", result["state"])
        self.assertFalse(result["details"]["passed"])
        self.assertTrue(any(line.startswith("CTA:") for line in result["details"]["failing_lines"]))

    def test_a_blocked_look_fails_the_check(self):
        plan = [rig.look_doc("failed", failing_lines=[("type", "headline is too small")])] * 3
        r = rig.Rig(self, look_plan=plan)
        result = page_check(r)
        self.assertEqual("done", result["state"])
        self.assertFalse(result["details"]["passed"])
        self.assertEqual("blocked", result["details"]["look_receipt"]["status"])
        self.assertIn("type is 7: headline is too small", result["details"]["failing_lines"])

    def test_a_refused_look_fails_the_check_with_its_recorded_reason(self):
        reason = ("visual-check-1: first_impression: its reason names no place on the page "
                  "('section 4', 'part 2' or one of standard.places)")
        r = rig.Rig(self, look_plan=[{**rig.look_doc("refused"), "reasons": [reason]}])
        result = page_check(r)
        self.assertEqual("done", result["state"])
        self.assertFalse(result["details"]["passed"])
        self.assertEqual("refused", result["details"]["look_receipt"]["status"])
        failing = " ".join(result["details"]["failing_lines"])
        self.assertIn("its reason names no place on the page", failing)
        self.assertNotIn("at round 1 of 3", failing)
        self.assertNotIn("once more", failing)

    def test_every_look_names_the_session_that_built_the_page(self):
        for ask in (page_check, version_b):  # Skill 71's real look refuses a page whose builder session is not known
            with self.subTest(ask.__name__):
                r = rig.Rig(self)
                write_words(r, changes={"form_headline": "Save your place."})
                self.assertEqual("done", ask(r)["state"])
                argv = r.called("visual_repair.py")[0]
                self.assertTrue(argv[argv.index("--builder-session") + 1].startswith("ufa-skill71-"))

    def test_look_only_uses_the_look_only_flag_and_stage(self):
        r = rig.Rig(self)
        result = page_check(r, look_only=True)
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["passed"])
        argv = r.called("visual_repair.py")[0]
        self.assertIn("--look-only", argv)
        self.assertIn("look-only", result["details"]["look_receipt"]["file"])
        records.check_shape("look_receipt", result["details"]["look_receipt"])

    def test_the_check_puts_the_stored_revision_at_skill_71s_page_path(self):
        r = rig.Rig(self)
        changed = rig.FIXTURE_HTML.replace("Start today", "Begin today")
        rig.seed_page(self, r.host, r.store, html=changed, revision=2)
        self.assertEqual("done", page_check(r, revision=2, with_look=False)["state"])
        current = (Path(r.workspace) / "runs/client-a/run-a/responsive-html/index.html").read_text(encoding="utf-8")
        self.assertEqual(changed, current)

    def test_a_missing_revision_is_refused(self):
        r = rig.Rig(self)
        result = page_check(r, revision=4)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))


class TestVersionB(unittest.TestCase):
    def test_version_b_is_built_as_one_named_idea_with_its_record(self):
        r = rig.Rig(self)
        write_words(r, changes={"form_headline": "Save your place."})
        result = version_b(r)
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual(("solo", "B", 1), (details["page_key"], details["version"], details["revision"]))
        self.assertEqual("B0", details["version_b"]["idea"])
        self.assertEqual("registration", details["version_b"]["number_to_move"])
        self.assertEqual(["the look", "the form", "every picture"], details["version_b"]["unchanged"])
        records.check("result", result)
        stored = r.store.get("client-a", "page_revision", "run-a:solo:B", revision=1)
        self.assertEqual(details["version_b"], stored["body"]["version_b"])
        self.assertEqual(stored["body"]["version_b"], details["version_b"])
        baseline = r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1)
        self.assertEqual(baseline["body"]["page_kind"], stored["body"]["page_kind"])
        self.assertEqual(baseline["body"]["promise_id"], stored["body"]["promise_id"])
        self.assertEqual(baseline["body"]["copy_revision"], stored["body"]["copy_revision"])
        self.assertEqual(1, len([a for a in r.called("build_version_b.py")]))
        cards = r.card_events()
        self.assertEqual(1, len(cards))
        self.assertEqual("run-a:solo:B", cards[0]["record"]["id"])
        self.assertEqual(details["version_b"]["file"], stored["body"]["version_b"]["file"])
        self.assertTrue((Path(r.workspace) / details["version_b"]["file"]).is_file())
        argv = r.called("build_version_b.py")[0]
        self.assertEqual("B0", argv[argv.index("--idea") + 1])
        self.assertEqual("2", argv[argv.index("--design-system") + 1])
        self.assertNotIn("--allow-paid", argv)

    def test_idea_b2_needs_its_own_paid_picture_approval(self):
        r = rig.Rig(self)
        refused = version_b(r, idea="B2")
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (refused["state"], refused["failure_code"], refused["retry"]))
        self.assertEqual([], r.host.children)
        allowed = version_b(r, idea="B2", picture_approval_id="approval-9")
        self.assertEqual("done", allowed["state"], allowed["message"])
        argv = r.called("build_version_b.py")[0]
        self.assertIn("--allow-paid", argv)
        self.assertEqual("approval-9", argv[argv.index("--picture-approval-id") + 1])

    def test_no_other_idea_ever_passes_allow_paid_even_with_an_approval(self):
        r = rig.Rig(self)
        result = version_b(r, idea="B1", picture_approval_id="approval-9")
        self.assertEqual("done", result["state"], result["message"])
        argv = r.called("build_version_b.py")[0]
        self.assertNotIn("--allow-paid", argv)

    def test_version_b_needs_a_stored_version_a_revision(self):
        r = rig.Rig(self)
        result = version_b(r, from_revision=4)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual([], r.called("build_version_b.py"))

    def test_fu6_the_approved_words_files_are_named_in_the_builders_flags(self):
        r = rig.Rig(self)
        write_words(r, changes={"form_headline": "Save your place."}, approved="Save your place.\n")
        result = version_b(r)
        self.assertEqual("done", result["state"], result["message"])
        run_dir = Path(r.host.run_folder(rig.CLIENT, rig.RUN))
        argv = r.called("build_version_b.py")[0]
        self.assertEqual(str(run_dir / "page/solo/version-b-changes.json"), argv[argv.index("--changes") + 1])
        self.assertEqual(str(run_dir / "page/solo/version-b-approved-copy.md"), argv[argv.index("--approved-copy") + 1])

    def test_fu6_ideas_b0_b3_and_b4_without_approved_words_are_refused_before_the_builder(self):
        for idea in ("B0", "B3", "B4"):
            with self.subTest(idea=idea):
                r = rig.Rig(self)
                result = version_b(r, idea=idea)
                self.assertEqual(("refused", "missing_prerequisite"),
                                 (result["state"], result["failure_code"]), result["message"])
                self.assertIn("page/solo/version-b-changes.json", result["message"])
                self.assertEqual([], r.called("build_version_b.py"))

    def test_fu6_idea_b6_without_approved_words_is_still_called(self):
        r = rig.Rig(self)
        result = version_b(r, idea="B6")
        self.assertEqual("done", result["state"], result["message"])
        called = r.called("build_version_b.py")
        self.assertEqual(1, len(called))
        self.assertNotIn("--changes", called[0])
        self.assertNotIn("--approved-copy", called[0])


class RealBuilderHost(rig.ScriptedSkill71Host):
    """The rig's host, with the real build_version_b.py; every other Skill 71 script stays scripted."""

    def __init__(self, folder, **more):
        super().__init__(folder, skills={71: str(SKILL71)}, **more)

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        if Path(argv[1]).name != "build_version_b.py":
            return super()._child(argv, environment, folder, input_text, timeout_seconds)
        return stand_ins._real_child(argv, {**environment, "TMPDIR": self.folder.as_posix(), "PYTHONDONTWRITEBYTECODE": "1"},
                                     folder, input_text, timeout_seconds)


class TestTheRealVersionBBuilder(unittest.TestCase):
    def run_with_b0_words(self):
        spec = importlib.util.spec_from_file_location("f22_fu6_shared_support", str(SHARED_SUPPORT))
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
        r = rig.Rig(self, host_class=RealBuilderHost)
        run_dir = support.Fixture(r.host.run_folder(rig.CLIENT, rig.RUN)).root
        write_words(r, changes=support.B0_CHANGES, approved="\n\n".join(support.APPROVED_B0) + "\n")
        return r, run_dir, support

    def test_fu6_words_left_from_b0_do_not_stop_an_idea_that_takes_no_words(self):
        for idea in ("B1", "B6", "B7"):
            with self.subTest(idea=idea):
                r, run_dir, _support = self.run_with_b0_words()
                result = version_b(r, idea=idea)
                self.assertEqual("done", result["state"], result["message"])
                self.assertNotIn("--changes", r.called("build_version_b.py")[0])
                self.assertEqual(idea, json.loads((run_dir / "version-b.json").read_text(encoding="utf-8"))["idea"])

    def test_fu6_the_real_builder_builds_idea_b0_from_the_pages_words_files(self):
        r, run_dir, support = self.run_with_b0_words()
        sources = ("copy/copy-manifest.json", "copy/public-copy.md", "conversion-plan.json", "image-map-upload/image-map.json")
        before = [(run_dir / rel).read_bytes() for rel in sources]
        result = version_b(r)
        self.assertEqual(before, [(run_dir / rel).read_bytes() for rel in sources], "the next page of the run is not built from version B's words")
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("B0", json.loads((run_dir / "version-b.json").read_text(encoding="utf-8"))["idea"])
        page = (Path(r.workspace) / result["details"]["html_file"]).read_text(encoding="utf-8")
        for line in support.APPROVED_B0:
            self.assertIn(line, page)


class RealPagesHost(RealBuilderHost):
    """The real intake, assembler and Version B builder; the checks and the look stay scripted, and what the run's words
    files held when each script was called is written down."""
    real = ("write_intake.py", "assemble_page.py", "build_version_b.py")

    def __init__(self, folder, **more):
        super().__init__(folder, **more)
        self.words_seen, self.dies_at, self.out_of_date = [], None, []

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        name = Path(argv[1]).name
        if folder:
            self.words_seen.append((name, words_in(folder)))
        if name == "conversion_check.py":
            self.out_of_date += out_of_date(argv[-1])
        if name == self.dies_at:
            raise KeyboardInterrupt
        if name in self.real and "--help" not in argv:
            return stand_ins._real_child(argv, {**environment, "TMPDIR": self.folder.as_posix(), "PYTHONDONTWRITEBYTECODE": "1"},
                                         folder, input_text, timeout_seconds)
        return super()._child(argv, environment, folder, input_text, timeout_seconds)


class TestTheWordsOfTwoAudienceGroups(unittest.TestCase):
    """One run holds one set of words files for every group's page, and Skill 71's Version B builder writes over them."""

    def setUp(self):
        self.r = rig.Rig(self, host_class=RealPagesHost, seed=False, store_seed=False)
        self.run_dir = Path(self.r.host.run_folder(rig.CLIENT, rig.RUN))
        spec = importlib.util.spec_from_file_location("f22_abfix_shared_support", str(SHARED_SUPPORT))
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
        fixture = support.Fixture(self.run_dir)
        photo = self.run_dir / fixture.brand["founder_photos"]
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(rig.PNG_390)
        self.own_words = self.words_now()
        self.lines = {}
        for page_key, group in (("solo", "solo founders"), ("creators", "creators")):
            lines = self.lines[page_key] = [line.replace("week", f"week for {group}") for line in support.APPROVED_B0[:1]] + [
                f"{line[:-1]} for {group}." for line in support.APPROVED_B0[1:]]
            write_words(self.r, page_key=page_key, approved="\n\n".join(lines) + "\n", changes={
                "copy": {"1": {"headline": lines[0], "support": [lines[1]]}, "5": {"headline": lines[2], "body": [lines[3]]}},
                "form_headline": lines[4]})

    def words_now(self):
        return words_in(self.run_dir)

    def build(self, page_key, version, brief=None):
        if version == "B":
            return version_b(self.r, page_key=page_key)
        command = rig.fresh_command("page.build")
        command["inputs"].update(page_key=page_key, page_kind="sales", picture_limit=0, picture_approval_id=None,
                                 ad_match_brief=brief, form_id=None)
        return self.r.adapter.handle(command)

    def built(self, page_key, version, brief=None):
        result = self.build(page_key, version, brief)
        self.assertEqual("done", result["state"], result["message"])
        return (Path(self.r.workspace) / result["details"]["html_file"]).read_text(encoding="utf-8")

    def holds(self, page_key, text):
        return [line in text for line in self.lines[page_key]]

    def test_each_groups_version_a_is_built_from_the_runs_own_words_and_each_version_b_from_its_own(self):
        pages = {(key, version): self.built(key, version) for key in ("solo", "creators") for version in ("A", "B")}
        for key, other in (("solo", "creators"), ("creators", "solo")):
            self.assertEqual([False] * 5, self.holds("solo", pages[key, "A"]))
            self.assertEqual([False] * 5, self.holds("creators", pages[key, "A"]))
            self.assertEqual([True] * 5, self.holds(key, pages[key, "B"]))
            self.assertEqual([False] * 5, self.holds(other, pages[key, "B"]))
        self.assertEqual(pages["solo", "A"], pages["creators", "A"])
        self.assertEqual(self.own_words, self.words_now())

    def test_a_page_begun_or_sent_back_later_leaves_every_other_page_its_own_words_for_its_version_b(self):
        self.built("solo", "A")
        names = ("copy/copy-manifest.json", "copy/public-copy.md", "copy/internal-manuscript.md", "conversion-plan.json", "font-action-plan/font-map.json")
        written = {name: (self.run_dir / name).read_bytes() for name in names}

        def the_run_holds(change):
            for name in names:
                (self.run_dir / name).write_bytes(change(written[name]))

        def words_of(who):
            return lambda raw: raw.replace(b"Section 3 ", who + b" 3 ").replace(b"DM Sans", b"Jost").replace(b"DM+Sans", b"Jost")

        the_run_holds(lambda raw: b"\n")  # as page.build empties them when it begins another page
        self.assertIn("Section 3 ", self.built("solo", "B"))
        self.assertEqual([b"\n"] * 5, [(self.run_dir / name).read_bytes() for name in names])
        for who in (b"Creators", b"Makers"):  # the other page as it was written, and again after its look sent it back
            the_run_holds(words_of(who))
            self.assertIn(f"{who.decode()} 3 ", self.built("creators", "A"))
        the_run_holds(words_of(b"Teams"))  # a third page is being written

        for key, revision, own, face in (("solo", 1, "Section 3 ", "DM+Sans"), ("creators", 1, "Creators 3 ", "Jost"), ("creators", 2, "Makers 3 ", "Jost")):
            with self.subTest(page=key, revision=revision):
                result = version_b(self.r, page_key=key, from_revision=revision)
                self.assertEqual("done", result["state"], result["message"])
                page = (Path(self.r.workspace) / result["details"]["html_file"]).read_text(encoding="utf-8")
                self.assertEqual([own], [one for one in ("Section 3 ", "Creators 3 ", "Makers 3 ", "Teams 3 ") if one in page])
                self.assertEqual([face], [one for one in ("DM+Sans", "Jost") if one in page])
                self.assertEqual([True] * 5, self.holds(key, page))

    def test_the_owners_own_new_words_stand_on_version_b_exactly(self):
        self.built("solo", "A")
        host, asked = self.r.host, []
        host.writes_pages, host.real = True, (*host.real, "desk.py")
        host.keep_file(rig.CLIENT, rig.RUN, "writing/facts.json", json.dumps({"answers": {}}).encode("utf-8"))
        intake = self.run_dir / "solo/A/r1-words/intake.json"  # the page's own, which its version B is built from
        intake.write_text(json.dumps({**json.loads(intake.read_text(encoding="utf-8")), "answers_file": "intake/none.json"}), encoding="utf-8")
        host.keep_file(rig.CLIENT, rig.RUN, "intake/none.json", b"{}")
        drafted = json.loads((self.run_dir / "page/solo/version-b-changes.json").read_text(encoding="utf-8"))

        def worker(client_id, run_id, role, instructions):
            asked.append((role, instructions))
            path = instructions.rsplit("_file=", 1)[1]
            scored = {"verdict": "pass", "criteria": {"fit": {"score": 9}}}
            host.keep_file(client_id, run_id, path, json.dumps(drafted if role == "builder" else scored).encode("utf-8"))
            return {"state": "started"}
        host.start_skill71_worker = worker
        for idea, own, sessions in (("B3", "Print one sunrise of your own in four weeks.", ["reviewer"]), ("B4", "Print my sunrise", ["reviewer"]),
                                    ("B0", "Print one sunrise of your own this month.", ["builder", "reviewer"])):
            with self.subTest(idea=idea):
                asked.clear()
                result = version_b(self.r, idea=idea, words=own)
                self.assertEqual("done", result["state"], result["message"])
                page = (Path(self.r.workspace) / result["details"]["html_file"]).read_text(encoding="utf-8")
                self.assertIn(own, page.replace("\u00a0", " ").replace("&nbsp;", " ").replace("&#160;", " "))
                self.assertEqual(sessions, [role for role, _ in asked])
                self.assertIn(f'said yes to them: "{own}"', asked[-1][1])
        refused = version_b(self.r, idea="B7", words="Print my sunrise")
        self.assertEqual(("refused", "invalid_input"), (refused["state"], refused["failure_code"]))

    def test_the_runs_own_words_are_back_after_a_failure_at_any_step_of_version_b(self):
        self.built("solo", "A")
        for name, failure in (("build_version_b.py", None), ("validate_page.py", (1, "FAIL: a check")),
                              ("validate_design.py", (-1, "")), ("visual_repair.py", None), ("the finish", None)):
            with self.subTest(step=name):
                self.r.host.check_failures = {name: failure} if failure else {}
                self.r.host.look_plan = [{"status": "nonsense"}] if name == "the finish" else [rig.look_doc("passed")]
                if name in ("build_version_b.py", "visual_repair.py"):
                    self.r.host.dies_at = name
                    with self.assertRaises(KeyboardInterrupt):
                        self.build("solo", "B")
                    self.r.host.dies_at = None
                else:
                    self.assertIn(self.build("solo", "B")["state"], ("failed", "unknown"))
                self.assertEqual(self.own_words, self.words_now())
                self.assertIsNone(self.r.store.get(rig.CLIENT, "page_revision", "run-a:solo:B"))

    def test_after_a_crash_in_the_middle_of_version_b_the_next_command_finds_the_runs_own_words(self):
        page = self.built("solo", "A")
        self.r.host.dies_at = "visual_repair.py"
        with mock.patch.object(rig.Skill71Adapter, "_put_words_back"), self.assertRaises(KeyboardInterrupt):
            self.build("solo", "B")  # the process is gone before anything is put back
        self.assertNotEqual(self.own_words, self.words_now())
        self.r.host.dies_at = None
        self.r.adapter = rig.Skill71Adapter(self.r.host, self.r.store, now=self.r.clock)
        self.assertEqual(page, self.built("creators", "A"))
        self.assertEqual(self.own_words, self.words_now())
        self.assertEqual([True] * 5, self.holds("solo", self.built("solo", "B")))
        self.assertEqual(self.own_words, self.words_now())

    def test_another_layout_that_failed_a_check_is_built_again_from_version_as_own_layout(self):
        self.built("solo", "A")
        record = self.run_dir / "responsive-html" / "design-record.json"
        own_record = record.read_bytes()
        self.r.host.check_failures = {"validate_design.py": (1, "FAIL: a check")}
        self.assertEqual("failed", version_b(self.r, idea="B7")["state"])
        self.assertEqual(own_record, record.read_bytes())
        self.r.host.check_failures = {}
        layouts = []
        for _build in range(2):  # the retry, then one more from the same Version A
            result = version_b(self.r, idea="B7")
            self.assertEqual("done", result["state"], result["message"])
            layouts.append(result["details"]["design_record"]["layout"])
            self.assertEqual(own_record, record.read_bytes())
        self.assertEqual(layouts[0], layouts[1])
        self.assertNotEqual(json.loads(own_record)["layout"], layouts[0])

    def test_a_words_file_the_run_does_not_have_is_gone_again_after_a_check_and_after_a_crash(self):
        for version in ("A", "B"):
            self.built("solo", version)
        stored = self.run_dir / "image-map-upload/image-map.json"  # Skill 71 reads this place before image-map.json
        beside = stored.with_name("notes.txt")
        beside.write_text("not a words file", encoding="utf-8")
        (self.run_dir / "image-map.json").write_text(
            stored.read_text(encoding="utf-8").replace("Picture for", "New picture for"), encoding="utf-8")
        stored.unlink()
        own_words, page = self.words_now(), self.built("creators", "A")
        self.assertIn("New picture for", page)
        for crash in (False, True):
            with self.subTest(crash=crash):
                if crash:
                    self.r.host.dies_at = "validate_page.py"
                    with mock.patch.object(rig.Skill71Adapter, "_put_words_back"), self.assertRaises(KeyboardInterrupt):
                        page_check(self.r, version="B")  # the process is gone before anything is put back
                    self.r.host.dies_at = None
                    self.assertTrue(stored.is_file())
                    self.r.adapter = rig.Skill71Adapter(self.r.host, self.r.store, now=self.r.clock)
                else:
                    self.assertTrue(page_check(self.r, version="B")["details"]["passed"])
                self.assertIsNotNone(self.seen_by("validate_page.py")["image-map-upload/image-map.json"])
                self.assertEqual(page, self.built("creators", "A"))
                self.assertEqual(own_words, self.words_now())
                self.assertEqual("not a words file", beside.read_text(encoding="utf-8"))

    def seen_by(self, name):
        return [words for script, words in self.r.host.words_seen if script == name][-1]

    def test_a_later_check_reads_the_words_the_page_was_built_from(self):
        for key in ("solo", "creators"):
            for version in ("A", "B"):
                self.built(key, version)
        for key, version in (("solo", "B"), ("creators", "B"), ("solo", "A")):
            with self.subTest(page=key, version=version):  # what page.install asks for once the page is in the account
                self.assertTrue(page_check(self.r, page_key=key, version=version)["details"]["passed"])
                for script in ("validate_page.py", "conversion_check.py", "visual_repair.py"):
                    words = self.seen_by(script)
                    if version == "A":
                        self.assertEqual(self.own_words, words)
                    else:
                        self.assertEqual([True] * 5, self.holds(key, words["copy/public-copy.md"].decode("utf-8")))
                self.assertEqual(self.own_words, self.words_now())

    def test_version_b_keeps_the_ad_it_was_built_for_when_another_page_is_built_without_one(self):
        headline = json.loads(self.own_words["copy/copy-manifest.json"])["copy"]["1"]["headline"]
        self.built("solo", "A", {**rig.fresh_command("page.build")["inputs"]["ad_match_brief"], "promise": headline,
                                 "image": None, "destination_kind": "offer_page"})
        result = version_b(self.r, idea="B6")  # an idea that leaves the headline, and so the ad promise, on the page
        self.assertEqual("done", result["state"], result["message"])
        self.built("creators", "A")
        for version in ("B", "A"):
            page_check(self.r, version=version, with_look=False)
        self.assertEqual([], self.r.host.out_of_date)

    def test_a_promoted_version_b_is_checked_with_its_own_words_and_is_the_base_of_the_next_version_b(self):
        self.built("solo", "A")
        self.built("solo", "B")
        winner = self.r.store.get(rig.CLIENT, "page_revision", "run-a:solo:B")
        body = {**copy.deepcopy(winner["body"]), "version": "A", "version_b": None}  # as experiments/finish/finish.py promotes it
        self.r.store.put("page_revision", {**copy.deepcopy(winner), "record_id": "run-a:solo:A", "revision": 2, "body": body})
        self.assertTrue(page_check(self.r, revision=2)["details"]["passed"])
        for script, ask in (("validate_page.py", None), ("build_version_b.py", {"idea": "B6", "from_revision": 2})):
            if ask:
                result = version_b(self.r, **ask)
                self.assertEqual("done", result["state"], result["message"])
            self.assertEqual([True] * 5, self.holds("solo", self.seen_by(script)["copy/public-copy.md"].decode("utf-8")))
            self.assertEqual(self.own_words, self.words_now())


class TestNoUncontrolledEditsOrLiveGeneration(unittest.TestCase):
    def test_no_paid_generation_on_a_build_or_a_question_or_a_change(self):
        r = rig.Rig(self)
        self.assertEqual("done", r.adapter.handle(rig.fresh_command("page.build"))["state"])
        command = rig.fresh_command("page.change_by_asking")
        command["inputs"]["instruction"] = "Add a new section about proof."
        self.assertEqual("done", r.adapter.handle(command)["state"])
        self.assertEqual("done", r.adapter.handle(rig.fresh_command("page.add_question"))["state"])
        for argv in r.argvs():
            self.assertNotIn("--allow-paid", argv)
        asked = [Path(argv[1]).name for argv in r.argvs() if "--help" not in argv]
        self.assertNotIn("picture.make", asked)
        self.assertEqual(["write_intake.py", "assemble_page.py", "validate_page.py", "validate_design.py",
                          "conversion_check.py", "visual_repair.py", "validate_page.py", "validate_design.py",
                          "conversion_check.py"], asked)

    def test_every_edit_is_a_new_revision_and_the_earlier_ones_stay(self):
        r = rig.Rig(self)
        rev1 = copy.deepcopy(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
        html1 = (Path(r.workspace) / rev1["body"]["html_file"]).read_bytes()
        self.assertEqual("done", r.adapter.handle(rig.fresh_command("page.build"))["state"])
        rev2 = copy.deepcopy(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        html2 = (Path(r.workspace) / rev2["body"]["html_file"]).read_bytes()
        self.assertEqual("done", r.adapter.handle(rig.fresh_command("page.add_question"))["state"])
        self.assertEqual(rev1, r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
        self.assertEqual(rev2, r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual(html1, (Path(r.workspace) / rev1["body"]["html_file"]).read_bytes())
        self.assertEqual(html2, (Path(r.workspace) / rev2["body"]["html_file"]).read_bytes())
        rev3 = r.store.get("client-a", "page_revision", "run-a:solo:A", revision=3)
        self.assertTrue(rev3["body"]["needs_look"])
        self.assertEqual([rev1, rev2, rev3], [r.store.get("client-a", "page_revision", "run-a:solo:A", revision=n) for n in (1, 2, 3)])


if __name__ == "__main__":
    unittest.main()
