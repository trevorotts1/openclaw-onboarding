#!/usr/bin/env python3
"""D16: repair loop and Skill 71 wiring (design system 2).

Every company, address and word is fictional and marked TEST-ONLY. No test opens a
browser, calls a model or reaches the network: the page renderer is a flat-picture
stand-in, the reviewer is a scripted stand-in writing real Review Receipt v2 files
through the real scripts/write_review.py, and the stage gate runs offline.
"""
import contextlib
import hashlib
import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SKILL_ROOT = ROOT
sys.path.insert(0, str(SCRIPTS))
import render_page  # noqa: E402
import stage_gate  # noqa: E402
import visual_check  # noqa: E402
import visual_repair  # noqa: E402
import write_review  # noqa: E402

EXEC = sys.executable
SHARED = next((p / "shared-utils" for p in ROOT.parents
               if (p / "shared-utils" / "signature_launch" / "design").is_dir()), None)
STAGE_CONTRACT = json.loads((ROOT / "references" / "stage-contract.json").read_text(encoding="utf-8"))
RUN_SCHEMA_SHA = "4ecb1f8dde3ac43c0c9c8a3e484a6f5674243cb8f60bdd897eea0a1eeebf482e"
VERSION = "1.3.42"
# The five written rules this piece touches (SKILL.md is checked by its version line and
# section instead, because the integrator bumps its version line after D16).
ADD_ONLY_DOCS = {
    "references/html-qc-rubric.md": (10480, "65427fbcb972e30afe0e2d10f037d420f3c471d1c1db16575583651bd3f357be"),
    "references/qc-contract.md": (32922, "a82266ade2a2ee8d1db626882307e14c1e6cf85df05ef506f48a63eca4fbdd05"),
    "references/artifact-contracts.md": (78068, "f9da2679252fa04911e37af8f46d19400c5fd434d2880cf55b18f58636981c94"),
    "adapters/claude-nine/README.md": (3571, "b7b0d7f49c038525952c2cbe2e1bd2db9bc89ec44918e63c5087fda34218573a"),
    "adapters/openclaw/README.md": (3755, "54bf89009ad07162c6b482bcf6738b2346f4f40690202d5cdf0cd363468614a1"),
}
GOOD_REASON = "In section 1 the page is clean, readable and clearly made for this test."

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>TEST-ONLY page</title>
<style>
:root {
  --sl-space-3: 0.75rem;
  --sl-space-4: 1rem;
  --sl-space-5: 1.5rem;
  --sl-text-body: 1rem;
  --sl-text-lead: 1.125rem;
  --sl-text-subheading: 1.5rem;
  --sl-text-heading: 2rem;
}
</style>
</head>
<body>
<main>
<section data-section="1" data-block="hero-bright-photo" data-ground="ground_light">
  <h1>TEST-ONLY headline</h1>
  <img src="https://media.example.test/one.png" alt="TEST-ONLY picture one" width="10" height="10" data-image-slot="IMG-001">
</section>
<section data-section="2" data-block="pain-split" data-ground="ground_light">
  <p>TEST-ONLY body line</p>
  <img src="https://media.example.test/two.png" alt="TEST-ONLY picture two" width="10" height="10" data-image-slot="IMG-002">
</section>
<section data-section="3" data-block="pain-photo-caption" data-ground="ground_light">
  <p>TEST-ONLY third line</p>
  <img src="https://media.example.test/three.png" alt="TEST-ONLY picture three" width="10" height="10" data-image-slot="IMG-003">
</section>
</main>
</body>
</html>
"""

REVIEWER_SCRIPT = r'''#!/usr/bin/env python3
"""TEST-ONLY scripted reviewer: reads the sight word, scores the packet, writes real receipts."""
import contextlib
import io
import json
import os
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(os.environ["SKILL71_TEST_SKILL_ROOT"])
sys.path.insert(0, str(ROOT / "scripts"))
import visual_check  # noqa: E402
import write_review  # noqa: E402


def flag(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


stage, round_no = flag("--stage"), int(flag("--round") or 1)
run_dir = Path.cwd()
folder = run_dir / "private" / "visual-check" / stage
packet = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
letters = json.loads(visual_check.LETTERS.read_text(encoding="utf-8"))
with Image.open(folder / "sight-test.png") as im:
    grey = im.convert("L")
word = ""
for i in range(6):
    rows = ["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                    for x in range(5)) for y in range(7)]
    word += next(letter for letter, shape in letters.items() if shape == rows)
flags = ["--look-only"] if stage == "look-only" else ["--live"] if stage == "ghl-install-test" else []
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    code = visual_check.main(["sight-test", str(run_dir), *flags, "--word", word])
if code != 0:
    sys.exit(1)
plan = json.loads(Path(os.environ["SKILL71_TEST_PLAN"]).read_text(encoding="utf-8"))
entry = plan[min(round_no - 1, len(plan) - 1)] if plan else {}
low = entry.get("low") or {}
reason = entry.get("reason") or "In section 1 the page is clean, readable and clearly made for this test."
if len(reason) < 45:
    reason = reason + " for this test fixture fixture."
scores = {}
for line in packet["lines_to_score"]:
    scores[line] = {"score": low.get(line, entry.get("default", 9)), "note": reason}
auto = entry.get("auto") or []
verdict = entry.get("verdict") or ("fail" if (low or auto) else "pass")
defects = entry.get("defects") or (["the planned defect shows on this look"] if verdict == "fail" else [])
packet_rel = (folder / "packet.json").relative_to(run_dir).as_posix()
for number in (1, 2):
    argv = ["write_review.py", str(run_dir), stage, f"visual-check-{number}",
            "--artifact", packet_rel, "--author-session", packet.get("builder_session") or "builder-session-1",
            "--scores", json.dumps(scores), "--verdict", verdict,
            "--automatic-failures", json.dumps(auto), "--specific-defects", json.dumps(defects),
            "--performed-check", "Opened every picture in the packet, phone and desktop.",
            "--next-current-artifact", "the look result of this page"]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        sys.argv = argv
        code = write_review.main()
    if code != 0:
        sys.exit(1)
sys.exit(0)
'''


FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""TEST-ONLY stand-in for the `claude` program, on its own folder's PATH.

It refuses a --session-id that uuid.UUID() will not take and a second use of an ID it has
already seen, exactly as the real one does; anything else is handed to the scripted reviewer
of REVIEWER_SCRIPT. The argv it was started with is logged to SKILL71_TEST_CLAUDE_LOG."""
import json
import os
import sys
import uuid
from pathlib import Path

seen = Path(os.environ["SKILL71_TEST_SESSION_IDS"])
argv = sys.argv[1:]
with open(os.environ["SKILL71_TEST_CLAUDE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\n")
if "--session-id" not in argv:
    print("no --session-id was given", file=sys.stderr)
    sys.exit(2)
session = argv[argv.index("--session-id") + 1]
try:
    uuid.UUID(session)
except ValueError:
    print("Error: --session-id must be a valid UUID", file=sys.stderr)
    sys.exit(1)
known = seen.read_text(encoding="utf-8").split()
if session in known:
    print("Error: session id already in use", file=sys.stderr)
    sys.exit(1)
seen.write_text(" ".join([*known, session]) + "\n", encoding="utf-8")
argv.remove("--print")
argv.remove("--session-id")
argv.remove(session)
sys.argv = [
    os.environ["SKILL71_TEST_REVIEWER_SCRIPT"],
    "--stage", os.environ.get("SKILL71_REPAIR_STAGE", "responsive-html"),
    "--round", os.environ.get("SKILL71_REPAIR_ROUND", "1"),
    *argv,
]
# The brief text names its round and stage; carry them to the scripted reviewer.
import re
if argv:
    m = re.search(r"round (\d+) of \d+ \(([^)]+)\)", argv[0])
    if m:
        sys.argv[sys.argv.index("--round") + 1] = m.group(1)
        sys.argv[sys.argv.index("--stage") + 1] = m.group(2)
with open(sys.argv[0], encoding="utf-8") as f:
    code = compile(f.read(), sys.argv[0], "exec")
exec(code, {"__name__": "__main__", "__file__": sys.argv[0]})
'''


def flat(path, width, height, colour=(20, 20, 40)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (width, height), colour).save(path)
    return path


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Fixture:
    """One TEST-ONLY design system 2 run folder ready to look at."""

    def __init__(self, tmp, *, design_system=2, page=PAGE):
        self.tmp = Path(tmp)
        self.run_dir = self.tmp / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.page = self.run_dir / "responsive-html" / "index.html"
        self.page.parent.mkdir(parents=True, exist_ok=True)
        self.page.write_text(page, encoding="utf-8")
        (self.run_dir / "responsive-html" / "page.txt").write_text(page, encoding="utf-8")
        (self.run_dir / "copy").mkdir(parents=True, exist_ok=True)
        (self.run_dir / "copy" / "public-copy.md").write_text("TEST-ONLY public line.\n", encoding="utf-8")
        (self.run_dir / "copy" / "internal-manuscript.md").write_text("TEST-ONLY manuscript line.\n", encoding="utf-8")
        write_json(self.run_dir / "intake.json", {
            "design_system": design_system, "page_kind": "sales", "copy_version": "standard",
            "brand_owner": "fixture", "test_run": True})
        write_json(self.run_dir / "conversion-plan.json", {
            "schema": "TEST-ONLY plan", "copy_version": "standard", "temperature": "cold"})
        self.reviewer_script = self.tmp / "reviewer.py"
        self.reviewer_script.write_text(REVIEWER_SCRIPT, encoding="utf-8")
        self.plan_path = self.tmp / "review-plan.json"

    def plan(self, rounds):
        write_json(self.plan_path, rounds)
        return self.plan_path

    def fake_render(self, argv):
        out, width = Path(argv[2]), int(argv[4])
        tall = {390: 2400, 1440: 1800}[width]
        flat(out / f"{width}.png", width, tall)
        return 0

    @contextlib.contextmanager
    def env(self, **extra):
        keep = {k: v for k, v in os.environ.items()
                if k not in (*write_review.SESSION_ENV_VARS, "SKILL71_REVIEWER_MODEL",
                             "SKILL71_REVIEWER_CMD", "SKILL71_RUNTIME", "SKILL71_PICTURE_REMAKE_CMD")}
        keep.update({"OPENCLAW_SESSION_ID": "builder-session-1",
                     "SKILL71_TEST_SKILL_ROOT": str(ROOT),
                     "SKILL71_TEST_PLAN": str(self.plan_path)})
        keep.update(extra)
        with mock.patch.dict(os.environ, keep, clear=True):
            yield

    def reviewer_cmd(self):
        return (f"{shlex.quote(EXEC)} {shlex.quote(str(self.reviewer_script))} "
                "--stage {stage} --round {round}")

    def fake_claude(self, tmp):
        """A TEST-ONLY stand-in for the `claude` program, in its own folder (see FAKE_CLAUDE)."""
        folder = Path(tmp) / "bin"
        folder.mkdir(parents=True, exist_ok=True)
        self.claude_seen = Path(tmp) / "session-ids-seen.txt"
        self.claude_seen.write_text("", encoding="utf-8")
        self.claude_log = Path(tmp) / "claude-argv.jsonl"
        self.claude_log.write_text("", encoding="utf-8")
        script = folder / "claude"
        script.write_text(FAKE_CLAUDE, encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return folder

    def reviewer_sessions(self):
        return [json.loads(path.read_text(encoding="utf-8"))["reviewer_session"] for path in
                sorted((self.run_dir / "private" / "reviews" / "responsive-html").glob("*.review.json"))]

    def repair(self, *args, plan=None, extra_env=None, patch_render=True, reviewer=True, extra_args=()):
        if plan is not None:
            self.plan(plan)
        env = {"SKILL71_REVIEWER_CMD": self.reviewer_cmd() if reviewer else ""}
        env.update(extra_env or {})
        out = io.StringIO()
        patch = mock.patch.object(render_page, "main", self.fake_render)
        if patch_render:
            patch.start()
        try:
            with self.env(**env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    code = visual_repair.main([str(self.run_dir), *[str(a) for a in (*args, *extra_args)]])
                except SystemExit as exc:
                    code = exc.code
        finally:
            if patch_render:
                patch.stop()
        return code, out.getvalue()

    def events(self):
        path = self.run_dir / "private" / "run-events.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def folder(self):
        return self.run_dir / "private" / "visual-check" / "responsive-html"

    def round_doc(self, number):
        return json.loads((self.folder() / f"round-{number}.json").read_text(encoding="utf-8"))

    def report(self):
        return json.loads((self.run_dir / "private" / "repairs" / "responsive-html" / "report.json").read_text(encoding="utf-8"))


class FixtureCase(unittest.TestCase):
    def make(self, **kw):
        self.tmp = Path(tempfile.mkdtemp(prefix="d16-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        fx = Fixture(self.tmp, **kw)
        self.addCleanup(lambda: None)
        return fx


class ContractAndDocsTest(unittest.TestCase):
    def test_d16_a2_stage_order_is_the_same_fifteen_names(self):
        self.assertEqual(STAGE_CONTRACT["stage_order"], [
            "intake", "copy", "font-action-plan", "desktop-wireframe", "mobile-tablet",
            "visual-mockup", "image-inventory-prompts", "image-generation-qc", "image-map-upload",
            "design-board", "final-mockups", "responsive-html", "ghl-install-test",
            "publish-verify", "automation-wiring"])
        self.assertEqual(len(STAGE_CONTRACT["stages"]), 15)
        self.assertEqual(sorted(STAGE_CONTRACT["stages"]), sorted(STAGE_CONTRACT["stage_order"]))

    def test_d16_a2_run_events_schema_is_byte_identical(self):
        self.assertEqual(sha_file(ROOT / "references" / "run-events.schema.json"), RUN_SCHEMA_SHA)

    def test_d16_a6_version_markers_are_unchanged_and_equal(self):
        lines = (ROOT / "SKILL.md").read_text(encoding="utf-8").splitlines()
        version_line = next(l for l in lines[1:] if l.startswith("version:"))
        self.assertEqual(version_line.split(":", 1)[1].strip(), VERSION)
        self.assertEqual((ROOT / "VERSION").read_text(encoding="utf-8").strip(), VERSION)
        self.assertEqual((ROOT / "skill-version.txt").read_text(encoding="utf-8").strip(), VERSION)

    def test_d16_a1_the_five_written_rules_only_gained_lines(self):
        for rel, (size, digest) in ADD_ONLY_DOCS.items():
            data = (ROOT / rel).read_bytes()
            self.assertGreaterEqual(len(data), size, rel)
            self.assertEqual(hashlib.sha256(data[:size]).hexdigest(), digest,
                             f"{rel}: an original line was changed or removed")
            self.assertNotEqual(hashlib.sha256(data).hexdigest(), digest, f"{rel}: no addition found")
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("## Design system 2 wiring (D16)", skill)
        self.assertIn("python3 -m launcher_core.cli dependencies --install`.\n", skill)
        notes = (ROOT / "adapters" / "claude-nine" / "README.md").read_text(encoding="utf-8")
        self.assertIn("a reviewer subagent does it", notes)
        self.assertIn("9Router", notes)
        self.assertIn("The sight test comes first", notes)
        for rel in ("references/design-system-2.md", "scripts/visual_repair.py",
                    "tests/test_design_system_switch.py"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        allow = json.loads((ROOT / "repo-integration" / "skill71-sync-allowlist.json").read_text(encoding="utf-8"))
        self.assertIn("scripts/visual_repair.py", allow["classes"]["neutral"]["globs"])
        self.assertIn("references/design-system-2.md", allow["classes"]["neutral"]["globs"])
        self.assertIn("tests/test_design_system_switch.py", allow["classes"]["neutral"]["globs"])


class StageContractTest(unittest.TestCase):
    def test_d16_a3_responsive_html_and_live_look_validators_are_wired(self):
        html = STAGE_CONTRACT["stages"]["responsive-html"]["validators"]
        self.assertIn("python3 scripts/validate_design.py {run_dir}", html)
        self.assertIn("python3 ../shared-utils/signature_launch/design/conversion/conversion_check.py {run_dir}", html)
        self.assertIn("python3 scripts/visual_check.py verify {run_dir}", html)
        live = STAGE_CONTRACT["stages"]["ghl-install-test"]["validators"]
        self.assertIn("python3 scripts/visual_check.py verify {run_dir} --live", live)
        self.assertIn("python3 scripts/compare_sheet.py {run_dir}", html)  # existing validators kept

    def test_d16_a1_design_system_1_runs_each_new_validator_as_not_applicable(self):
        tmp = tempfile.TemporaryDirectory(prefix="d16-ds1-")
        self.addCleanup(tmp.cleanup)
        run_dir = Path(tmp.name) / "run"
        write_json(run_dir / "intake.json", {"page_kind": "sales", "copy_version": "standard"})
        (run_dir / "responsive-html").mkdir(parents=True)
        (run_dir / "responsive-html" / "index.html").write_text("<html></html>", encoding="utf-8")
        commands = [
            [EXEC, str(SCRIPTS / "validate_design.py"), str(run_dir)],
            [EXEC, str(SHARED / "signature_launch" / "design" / "conversion" / "conversion_check.py"), str(run_dir)],
            [EXEC, str(SCRIPTS / "visual_check.py"), "verify", str(run_dir)],
            [EXEC, str(SCRIPTS / "visual_check.py"), "verify", str(run_dir), "--live"],
        ]
        for command in commands:
            proc = subprocess.run(command, cwd=str(ROOT), text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, (command, proc.stdout, proc.stderr))
            self.assertIn("not applicable", (proc.stdout + proc.stderr).lower(), command)

    def test_d16_a3_design_system_2_cannot_close_responsive_html_without_a_passing_look(self):
        tmp = Path(tempfile.mkdtemp(prefix="d16-gate-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, True)
        fx = Fixture(tmp / "fx")
        # a trimmed contract copy: the real look validator stays, the rest is a noop fixture
        contract = json.loads(json.dumps(STAGE_CONTRACT))
        spec = contract["stages"]["responsive-html"]
        spec["validators"] = ["python3 scripts/visual_check.py verify {run_dir}"]
        spec["artifacts"] = []
        spec["depends_on"] = []
        spec["review_required"] = False
        spec["min_scores"] = None
        contract_path = write_json(tmp / "contract.json", contract)
        compare = fx.run_dir / "responsive-html" / "compare"
        compare.mkdir(parents=True, exist_ok=True)
        for width in (1440, 390):
            (compare / f"compare-{width}-01.png").write_bytes(b"\x89PNG")
        write_json(compare / "compare-report.json", {
            "tool": "compare_sheet.py",
            "drift": {"status": "pass", "widths": {"1440": {"failures": [], "table": []},
                                                   "390": {"failures": [], "table": []}}}})
        write_json(fx.run_dir / "private" / "receipts" / "responsive-html.json", {
            "stage": "responsive-html", "status": "pass", "author_agent": "builder-agent",
            "author_session": "builder-session-1", "started_at": "2026-12-23T00:00:00+00:00",
            "finished_at": "2026-12-23T00:05:00+00:00"})
        env = {**os.environ, "STAGE_GATE_CONTRACT": str(contract_path)}
        for var in write_review.SESSION_ENV_VARS:
            env.pop(var, None)
        proc = subprocess.run([EXEC, str(SCRIPTS / "stage_gate.py"), "close", str(fx.run_dir), "responsive-html"],
                              cwd=str(ROOT), text=True, capture_output=True, env=env)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("run visual_check.py packet first", proc.stdout)
        # produce a genuine passing look with the repair loop and its scripted reviewer
        code, out = fx.repair(plan=[{"default": 9}])
        self.assertEqual(code, 0, out)
        proc = subprocess.run([EXEC, str(SCRIPTS / "stage_gate.py"), "close", str(fx.run_dir), "responsive-html"],
                              cwd=str(ROOT), text=True, capture_output=True, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        state = json.loads((fx.run_dir / "private" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["stages"]["responsive-html"]["status"], "closed")


class IntakeFlagsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="d16-intake-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.brand = {"brand_id": "fixture", "palette": {"gold": "#AA8800", "navy": "#101828", "cream": "#FAF6ED"},
                      "fonts": {"display": "Fixture Serif", "body": "Fixture Sans", "accent": "Fixture Script"},
                      "layout_thresholds": {"card_grid_min_repetitions": 4}}

    def run_intake(self, run_dir, *extra):
        write_json(run_dir / "brand.json", self.brand)
        argv = [EXEC, str(SCRIPTS / "write_intake.py"), str(run_dir), "--page-version", "standard",
                "--brand-owner", "fixture", "--brand-file", "brand.json", "--image-cap", "2", "--test-run", *extra]
        return subprocess.run(argv, cwd=str(run_dir), text=True, capture_output=True)

    def test_d16_a1_no_design_system_value_records_nothing_new(self):
        run_dir = self.tmp / "legacy"
        run_dir.mkdir()
        proc = self.run_intake(run_dir)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        for key in ("design_system", "traffic_temperature", "ad_match", "brand_flags"):
            self.assertNotIn(key, intake)
        self.assertEqual(intake["page_version"], "standard")
        self.assertNotIn("single_cta_design", (run_dir / "brand.json").read_text(encoding="utf-8"))

    def test_d16_a1_design_system_2_records_the_three_inputs_and_brand_flag(self):
        run_dir = self.tmp / "ds2"
        run_dir.mkdir()
        brief = {"promise": "TEST-ONLY promise", "offer": "TEST-ONLY offer", "source": "TEST-ONLY ad"}
        write_json(run_dir / "brief.json", brief)
        proc = self.run_intake(run_dir, "--design-system", "2", "--traffic-temperature", "warm",
                               "--ad-match", "brief.json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        intake = json.loads((run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(intake["design_system"], 2)
        self.assertEqual(intake["traffic_temperature"], "warm")
        self.assertEqual(intake["ad_match"], brief)
        self.assertEqual(intake["brand_flags"], {"layout_thresholds": {"single_cta_design": True}})
        brand = json.loads((run_dir / "brand.json").read_text(encoding="utf-8"))
        self.assertIs(brand["layout_thresholds"]["single_cta_design"], True)
        self.assertEqual(brand["layout_thresholds"]["card_grid_min_repetitions"], 4)  # existing flags kept

    def test_d16_a1_bad_flags_are_refused(self):
        run_dir = self.tmp / "bad"
        run_dir.mkdir()
        proc = self.run_intake(run_dir, "--design-system", "3")
        self.assertEqual(proc.returncode, 2)
        proc = self.run_intake(run_dir, "--design-system", "2", "--ad-match", "missing.json")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("REFUSED", proc.stdout)
        self.assertFalse((run_dir / "intake.json").exists())


class ReviewerSessionTest(FixtureCase):
    def fake_claude_env(self, fx):
        return {"PATH": str(fx.tmp / "bin") + os.pathsep + os.environ.get("PATH", ""),
                "SKILL71_TEST_SESSION_IDS": str(fx.claude_seen),
                "SKILL71_TEST_CLAUDE_LOG": str(fx.claude_log),
                "SKILL71_TEST_REVIEWER_SCRIPT": str(fx.reviewer_script)}

    def test_d16fu1_a1_the_claude_nine_reviewers_carry_valid_uuids_and_they_are_recorded(self):
        fx = self.make()
        fx.fake_claude(fx.tmp)
        reason = "In section 1 the type is too small and tightly set."
        code, out = fx.repair(plan=[{"low": {"type": 7}, "reason": reason}, {"default": 9}],
                              reviewer=False, extra_env=self.fake_claude_env(fx),
                              extra_args=("--runtime", "claude-nine"))
        self.assertEqual(code, 0, out)
        starts = [json.loads(line) for line in fx.claude_log.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(len(starts), 2, starts)
        used = []
        for argv in starts:
            self.assertEqual(argv[:3], ["--print", "--session-id", argv[2]])
            used.append(uuid.UUID(argv[2]))  # must be a valid UUID, as `claude --help` demands
        self.assertEqual(fx.claude_seen.read_text(encoding="utf-8").split(),
                         [str(u) for u in used])
        # the ID really used is the one named in the round's record and in the receipts
        reviewer_sessions = fx.reviewer_sessions()
        for number, session in enumerate(used, 1):
            self.assertEqual(fx.round_doc(number).get("reviewer_session"), str(session))
            self.assertEqual(fx.report()["rounds"][number - 1].get("reviewer_session"), str(session))
        self.assertLessEqual(set(reviewer_sessions), {str(u) for u in used})
        self.assertNotIn("builder-session-1", reviewer_sessions)
        self.assertEqual(fx.round_doc(2)["status"], "passed")

    def test_d16fu1_a2_every_round_of_every_run_gets_a_fresh_id(self):
        # two rounds of one run, then the same rounds of a second run on the same machine
        fx = self.make()
        reason = "In section 1 the type is too small and tightly set."
        fx.fake_claude(fx.tmp)
        code, out = fx.repair(plan=[{"low": {"type": 7}, "reason": reason}, {"default": 9}],
                              reviewer=False, extra_env=self.fake_claude_env(fx),
                              extra_args=("--runtime", "claude-nine"))
        self.assertEqual(code, 0, out)
        fx2 = Fixture(fx.tmp / "second")
        fx2.plan([{"default": 9}])
        code, out = fx2.repair(reviewer=False, extra_env=self.fake_claude_env(fx),
                               extra_args=("--runtime", "claude-nine"))
        self.assertEqual(code, 0, out)
        seen = fx.claude_seen.read_text(encoding="utf-8").split()
        self.assertEqual(len(seen), 3, seen)
        self.assertEqual(len(set(seen)), 3, f"an ID was reused: {seen}")
        for session in seen:
            uuid.UUID(session)

    def test_d16fu1_a3_a_reviewer_started_again_after_a_crash_gets_another_id(self):
        fx = self.make()
        fx.fake_claude(fx.tmp)
        first, out = fx.repair(plan=[{"default": 9}], reviewer=False,
                               extra_env=self.fake_claude_env(fx),
                               extra_args=("--runtime", "claude-nine"))
        self.assertEqual(first, 0, out)
        # the same round is asked for again, as after a crash mid-round
        code, out = fx.repair(plan=[{"default": 9}], reviewer=False,
                              extra_env=self.fake_claude_env(fx),
                              extra_args=("--runtime", "claude-nine"))
        self.assertEqual(code, 0, out)
        seen = fx.claude_seen.read_text(encoding="utf-8").split()
        self.assertEqual(len(seen), len(set(seen)), seen)
        starts = [json.loads(line) for line in fx.claude_log.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual([a[2] for a in starts], seen)

    def test_d16fu1_a3_reviewer_and_builder_sessions_stay_separate(self):
        fx = self.make()
        fx.fake_claude(fx.tmp)
        code, out = fx.repair(plan=[{"default": 9}], reviewer=False,
                              extra_env=self.fake_claude_env(fx),
                              extra_args=("--runtime", "claude-nine", "--builder-session", "builder-session-1"))
        self.assertEqual(code, 0, out)
        starts = [json.loads(line)[2] for line in
                  fx.claude_log.read_text(encoding="utf-8").splitlines() if line]
        builder = fx.round_doc(1)["builder_session"]
        self.assertEqual(builder, "builder-session-1")
        for session in starts:
            self.assertNotEqual(session, builder)
            self.assertNotEqual(session.strip(), builder.strip())
        for receipt_session in fx.reviewer_sessions():
            self.assertNotEqual(receipt_session, builder)
        self.assertEqual(fx.round_doc(1)["status"], "passed")

    def test_d16fu1_a4_the_openclaw_route_and_a_custom_command_behave_as_before(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9}], reviewer=False,
                              extra_env={"SKILL71_REVIEWER_CMD": fx.reviewer_cmd()},
                              extra_args=("--runtime", "openclaw"))
        self.assertEqual(code, 0, out)
        self.assertEqual(fx.round_doc(1)["reviewer_session"], "skill71-look-responsive-html-r1")
        self.assertIn("skill71-look-responsive-html-r1", fx.reviewer_sessions())
        for template, runtime in ((None, "claude-nine"), (None, "claude-code")):
            argv = visual_repair.reviewer_argv(f"claude --print --session-id {{session}} {{brief_text}}",
                                               {"session": "abc", "brief_text": "text"})
            self.assertEqual(argv, ["claude", "--print", "--session-id", "abc", "text"])


class RouteSectionTest(FixtureCase):
    def test_d16fu1_a5_the_route_section_says_the_999_installer_provides_caf(self):
        text = (ROOT / "repo-integration" / "skill71-999-route-section.md").read_text(encoding="utf-8")
        self.assertIn("installer-registration/caf/install_caf.py", text)
        self.assertNotIn("does not provision it", text)
        self.assertNotIn("external prerequisite", text)


class RepairLoopTest(FixtureCase):
    def test_d16_a4_a5_three_failed_rounds_block_with_lines_named_and_copy_unchanged(self):
        fx = self.make()
        copy_before = sha_file(fx.run_dir / "copy" / "public-copy.md")
        low = {"type": 7}
        reason = "In section 1 the type is too small and tightly set."
        code, out = fx.repair(plan=[{"low": low, "reason": reason}] * 3)
        self.assertEqual(code, 1, out)
        self.assertIn("BLOCKED", out)
        self.assertIn("type is 7", out)
        for number in (1, 2, 3):
            round_doc = fx.round_doc(number)
            self.assertEqual(round_doc["round"], number)
            if number == 1:
                self.assertGreater(len(round_doc["lines_scored"]), 1)
                self.assertIn("type", round_doc["lines_scored"])
            else:
                self.assertEqual(round_doc["lines_scored"], ["type"])
            self.assertNotEqual(round_doc["status"], "passed")
        self.assertEqual(fx.round_doc(1)["status"], "failed")
        self.assertEqual(fx.round_doc(2)["status"], "failed")
        self.assertEqual(fx.round_doc(3)["status"], "blocked")
        self.assertEqual(fx.round_doc(3)["reported_status"], "failed")
        self.assertEqual(fx.round_doc(3)["failing_lines"][0]["line"], "type")
        self.assertEqual(fx.round_doc(3)["failing_lines"][0]["score"], 7)
        self.assertIn("In section 1 the type is too small", fx.round_doc(3)["failing_lines"][0]["reason"])
        events = fx.events()
        blocked = [e for e in events if e["event_type"] == "item_blocked"]
        closed = [e for e in events if e["event_type"] == "item_closed"]
        self.assertEqual(len(blocked), 3)
        self.assertEqual(closed, [])
        for event in blocked:
            self.assertEqual((event["stage"], event["item_id"]), ("responsive-html", "visual-check"))
            self.assertTrue(any("type is 7" in line for line in event["failures"]))
            self.assertTrue(event["blocked_at"])
        report = fx.report()
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("type is 7" in line for line in report["failing_lines"]))
        self.assertEqual(report["public_copy_sha256_before"], report["public_copy_sha256_after"])
        self.assertEqual(report["public_copy_sha256_before"], copy_before)
        self.assertTrue(report["copy_unchanged"])
        self.assertEqual(sha_file(fx.run_dir / "copy" / "public-copy.md"), copy_before)
        self.assertEqual(len(report["rounds"]), 3)
        # the move_token_step repair actually moved a token one scale step in round 1
        first_round = json.loads((fx.run_dir / "private" / "repairs" / "responsive-html" / "round-1-repair.json").read_text())
        applied = [r for r in first_round["repairs"] if r["applied"]]
        self.assertTrue(applied)
        self.assertEqual(applied[0]["repair"], "move_token_step")

    def test_d16_a4_after_a_repair_only_failed_lines_are_looked_at_again_and_a_pass_is_real(self):
        fx = self.make()
        reason = "In section 1 the type is too small and tightly set."
        code, out = fx.repair(plan=[{"low": {"type": 7}, "reason": reason}, {"default": 9}])
        self.assertEqual(code, 0, out)
        self.assertEqual(fx.round_doc(1)["status"], "failed")
        self.assertEqual(fx.round_doc(2)["status"], "passed")
        self.assertEqual(fx.round_doc(2)["lines_scored"], ["type"])
        events = fx.events()
        self.assertEqual([e["event_type"] for e in events], ["item_blocked", "item_closed"])
        self.assertEqual(events[-1]["stage"], "responsive-html")
        self.assertEqual(events[-1]["item_id"], "visual-check")
        self.assertTrue(events[-1]["closed_at"])
        report = fx.report()
        self.assertEqual((report["status"], report["failing_lines"]), ("passed", []))

    def test_d16_a4_a_look_without_receipts_never_records_a_pass(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9}], reviewer=False,
                              extra_env={"SKILL71_REVIEWER_CMD": f"{shlex.quote(EXEC)} -c pass"})
        self.assertEqual(code, 1, out)
        self.assertEqual(fx.round_doc(1)["status"], "no_sight")
        self.assertEqual(fx.report()["status"], "no_sight")
        self.assertFalse(any(e["event_type"] == "item_closed" for e in fx.events()))

    def test_d16_a5_every_named_defect_maps_to_an_allowed_repair(self):
        standard = json.loads((ROOT / "references" / "visual-standard.json").read_text(encoding="utf-8"))
        for line in standard["lines"]:
            self.assertIn(visual_repair.repair_for(line["id"]), visual_repair.ALLOWED_REPAIRS, line["id"])
        for fail in standard["automatic_fails"]:
            self.assertIn(visual_repair.repair_for(fail["id"]), visual_repair.ALLOWED_REPAIRS, fail["id"])
        self.assertEqual(set(visual_repair.ALLOWED_REPAIRS), {
            "swap_section_design", "move_token_step", "recrop_picture", "change_ground", "remake_picture"})

    def test_d16_a5_repairs_keep_copy_equal_and_paid_picture_needs_recorded_approval(self):
        fx = self.make()
        copy_before = sha_file(fx.run_dir / "copy" / "public-copy.md")
        marker = self.tmp / "remake-ran.txt"
        script = self.tmp / "remake.py"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]), encoding='utf-8')\n",
            encoding="utf-8")
        remake_cmd = f"{shlex.quote(EXEC)} {shlex.quote(str(script))} {{slot}} {{approval_id}}"
        # recrop, ground and token repairs all leave the copy alone
        intents = [
            {"repair": visual_repair.CHANGE_GROUND, "section": "3", "defects": ["colour_contrast"]},
            {"repair": visual_repair.MOVE_TOKEN, "section": "1", "defects": ["spacing_alignment"],
             "token": "--sl-space-4"},
            {"repair": visual_repair.RECROP, "section": "1", "defects": ["pictures"]},
        ]
        repairs, before, after = visual_repair.apply_repairs(fx.run_dir, intents)
        self.assertEqual(before, after)
        self.assertTrue(all(r["applied"] for r in repairs), repairs)
        page = fx.page.read_text(encoding="utf-8")
        self.assertRegex(page, r'<section[^>]*data-section="3"[^>]*data-ground="ground_dark"')
        self.assertIn("--sl-space-4: 1.5rem;", page)
        self.assertIn("object-position: 50% 35%;", page)
        self.assertEqual(sha_file(fx.run_dir / "copy" / "public-copy.md"), copy_before)
        # a paid picture remake is refused without a recorded approval and calls nothing
        remake_intent = [{"repair": visual_repair.REMAKE, "section": "1", "defects": ["garbled_word"]}]
        with self.assertRaises(visual_repair.RepairBlocked):
            visual_repair.apply_remake(fx.run_dir, "1", "approval-1", remake_cmd)
        repairs, _, _ = visual_repair.apply_repairs(fx.run_dir, remake_intent, approval_id="approval-1",
                                                    remake_cmd=remake_cmd)
        self.assertFalse(repairs[0]["applied"])
        self.assertIn("approval", repairs[0]["error"])
        self.assertFalse(marker.exists())
        self.assertFalse((fx.run_dir / "private" / "repairs" / "remake-picture-IMG-001.json").exists())
        # with the recorded approval, the approved route runs once and copy is still unchanged
        write_json(fx.run_dir / "private" / "approvals" / "paid-picture.json", {
            "approval_id": "approval-1", "kind": "paid_asset_budget", "status": "approved",
            "slot": "IMG-001", "approved_by": "fixture-owner"})
        repairs, _, after = visual_repair.apply_repairs(fx.run_dir, remake_intent, approval_id="approval-1",
                                                        remake_cmd=remake_cmd)
        self.assertTrue(repairs[0]["applied"], repairs)
        self.assertEqual(marker.read_text(encoding="utf-8").split(), ["IMG-001", "approval-1"])
        self.assertEqual(after, before)
        self.assertEqual(sha_file(fx.run_dir / "copy" / "public-copy.md"), copy_before)

    def test_d16_a5_paid_approval_must_be_approved_current_and_for_the_slot(self):
        fx = self.make()
        bad = [
            {"approval_id": "a1", "kind": "paid_asset_budget", "status": "pending", "slot": "IMG-001"},
            {"approval_id": "a1", "kind": "paid_asset_budget", "status": "approved", "slot": "IMG-999"},
            {"approval_id": "a1", "kind": "publish", "status": "approved", "slot": "IMG-001"},
            {"approval_id": "a1", "kind": "paid_asset_budget", "status": "approved", "slot": "IMG-001",
             "expires_at": "2000-01-01T00:00:00Z"},
        ]
        for index, record in enumerate(bad):
            path = fx.run_dir / "private" / "approvals" / f"bad-{index}.json"
            write_json(path, record)
            self.assertIsNone(visual_repair.recorded_paid_approval(fx.run_dir, "a1", "IMG-001"), record)


if __name__ == "__main__":
    unittest.main(verbosity=2)
