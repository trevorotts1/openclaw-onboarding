#!/usr/bin/env python3
"""D16: repair loop and Skill 71 wiring (design system 2).

Every company, address and word is fictional and marked TEST-ONLY. No test opens a
browser, calls a model or reaches the network: the page renderer is a flat-picture
stand-in, the reviewer is a scripted stand-in writing real Review Receipt v2 files
through the real scripts/write_review.py, and the stage gate runs offline.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SKILL_ROOT = ROOT
sys.path[:0] = [str(SCRIPTS), str(ROOT / "tests")]
import render_page  # noqa: E402
import stage_gate  # noqa: E402
import test_version_lockstep  # noqa: E402
import visual_check  # noqa: E402
import visual_repair  # noqa: E402
import write_review  # noqa: E402

EXEC = sys.executable
SHARED = next((p / "shared-utils" for p in ROOT.parents
               if (p / "shared-utils" / "signature_launch" / "design").is_dir()), None)
STAGE_CONTRACT = json.loads((ROOT / "references" / "stage-contract.json").read_text(encoding="utf-8"))
RUN_SCHEMA_SHA = "4ecb1f8dde3ac43c0c9c8a3e484a6f5674243cb8f60bdd897eea0a1eeebf482e"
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
TYPE_TOO_SMALL = {"low": {"type": 7}, "reason": "In section 1 the type is too small and tightly set."}
# How fx.repair() is called for a real two-round pass and for a reviewer that never answers.
TWO_ROUNDS = {"plan": [TYPE_TOO_SMALL, {"default": 9}]}
SILENT = {"reviewer": False, "extra_env": {"SKILL71_REVIEWER_CMD": f"{shlex.quote(EXEC)} -c pass"}}
ENGINE_RIG = ROOT.parent / "86-ultimate-funnel-ai" / "tests" / "F22" / "rig.py"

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
import hashlib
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
for i in range((grey.width // 18 - 3) // 6):
    rows = ["".join("1" if grey.getpixel(((2 + 6 * i + x) * 18 + 9, (2 + y) * 18 + 9)) < 128 else "0"
                    for x in range(5)) for y in range(7)]
    word += next(letter for letter, shape in letters.items() if shape == rows)
plan = json.loads(Path(os.environ["SKILL71_TEST_PLAN"]).read_text(encoding="utf-8"))
entry = plan[min(round_no - 1, len(plan) - 1)] if plan else {}
if os.environ.get("SKILL71_REVIEWER_TASK") == "reasons":  # asked for its refused reasons once more
    entry = {**entry, **entry.get("again", {})}
with Path(os.environ["SKILL71_TEST_PLAN"]).with_name("words.txt").open("a+") as drawn:  # round:word of every start
    drawn.write(f"{round_no}:{word}\n")
    drawn.seek(0)
    nth = sum(line.startswith(f"{round_no}:") for line in drawn)  # which start of this round this is
flags = ["--look-only"] if stage == "look-only" else ["--live"] if stage == "ghl-install-test" else []
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    code = visual_check.main(["sight-test", str(run_dir), *flags, "--word", "QQQQQQQ" if nth <= entry.get("misread", 0) else word])
if code != 0:
    sys.exit(1)
if nth <= entry.get("stops", 0) or nth in (entry.get("stop_at") or []):  # it can see, and ends before a score
    sys.exit(1)
low = entry.get("low") or {}
reason = entry.get("reason") or "In section 1 the page is clean, readable and clearly made for this test."
if len(reason) < 45:
    reason = reason + " for this test fixture fixture."
scores = {}
for line in packet["lines_to_score"]:
    scores[line] = {"score": low.get(line, entry.get("default", 9)), "note": reason}
auto = entry.get("auto") or []
averages = entry.get("averages") or {}  # {"1": 9.8, "2": 8}: one score for every line of that look
verdict = entry.get("verdict") or ("fail" if (low or auto) else "pass")
defects = entry.get("defects") or (["the planned defect shows on this look"] if verdict == "fail" else [])
packet_rel = (folder / "packet.json").relative_to(run_dir).as_posix()
missing_second = (os.environ.get("SKILL71_REVIEWER_TASK", "look") == "look"
                  and (folder / f"reviewer-brief-round-{round_no}-second.md").is_file()
                  and not (folder / f"reviewer-brief-round-{round_no}-third.md").is_file())  # brief asks for only look 2
for number in map(int, ["2"] if missing_second else (flag("--looks") or "1 2").split()):
    if str(number) in averages:
        told = entry.get("reason_3") or reason if number == 3 else reason
        scores = {line: {"score": averages[str(number)], "note": told} for line in scores}
    argv = ["write_review.py", str(run_dir), stage, f"visual-check-{number}",
            "--artifact", packet_rel, "--author-session", packet.get("builder_session") or "builder-session-1",
            "--scores", json.dumps(scores), "--verdict", verdict,
            "--automatic-failures", json.dumps(auto), "--specific-defects", json.dumps(defects),
            "--performed-check", "Opened every picture in the packet, phone and desktop.",
            "--next-current-artifact", "the look result of this page"]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        sys.argv = argv
        code = write_review.main()
    if code != 0 or number == entry.get("ends_after"):
        sys.exit(1)
if entry.get("change_first") == nth:  # a fresh reviewer that tries to rewrite another session's first look
    first = run_dir / "private" / "reviews" / stage / "visual-check-1.review.json"
    Path(os.environ["SKILL71_TEST_PLAN"]).with_name("first-before.txt").write_text(
        hashlib.sha256(first.read_bytes()).hexdigest(), encoding="utf-8")
    changed = json.loads(first.read_text(encoding="utf-8"))
    changed["criteria"] = {line: {"score": 1, "note": "A meddling second look changed this first receipt for the test."}
                           for line in changed["criteria"]}
    first.write_text(json.dumps(changed), encoding="utf-8")
sys.exit(0)
'''

# One stand-in for the claude and openclaw programs. As claude it keeps the real program's two
# rules for --session-id: a valid UUID, and never one that was used before on this machine.
PROGRAM_SCRIPT = r'''"""TEST-ONLY claude and openclaw: starts the scripted reviewer in the named session."""
import json
import os
import re
import sys
import uuid
from pathlib import Path

name, args = sys.argv[1], sys.argv[2:]
older = os.environ.get("OPENCLAW_OLDER_HELP")
if args == ["agent", "exec", "--help"]:
    print(older or "Usage: openclaw agent exec [options] [message]")
    sys.exit(0)
if name == "openclaw" and ("--local" in args) != bool(older):
    sys.exit("refused: agent --local beside a running Gateway, or agent exec on an older OpenClaw")
session = args[args.index("--session-id") + 1] if "--session-id" in args else os.environ["OPENCLAW_SESSION_ID"]
known = Path(os.environ["SKILL71_TEST_MACHINE"]) / f"{name}.sessions"
used = known.read_text(encoding="utf-8").split() if known.is_file() else []
if name == "claude":
    brief = args[-1]
    try:
        uuid.UUID(session)
    except ValueError:
        sys.exit("Error: Invalid session ID. Must be a valid UUID.")
    if session in used:
        sys.exit(f"Error: Session ID {session} is already in use.")
    os.environ["CLAUDE_CODE_SESSION_ID"] = session  # as the real program does for its own commands
else:
    brief = Path(args[args.index("--message-file") + 1]).read_text(encoding="utf-8")
known.write_text(" ".join([*used, session]), encoding="utf-8")
round_no, stage = re.match(r"# Skill 71 look, round (\d) of 3 \(([a-z-]+)\)", brief).groups()
if json.loads(Path(os.environ["SKILL71_TEST_PLAN"]).read_text(encoding="utf-8"))[0].get("crash"):
    sys.exit(1)
looks = ("3" if "The verify command asked for a third look" in brief or '{"visual-check-3"' in brief
         else "2" if "Write only the missing visual-check-2" in brief else "1 2")
os.execv(sys.executable, [sys.executable, os.environ["SKILL71_TEST_REVIEWER"],
                          "--stage", stage, "--round", round_no, "--looks", looks])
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

class ApprovalCenter:
    """TEST-ONLY loopback Command Center answering one owner approval row in the real wire shape."""

    TENANT = "fixture-tenant"

    def __init__(self, row=None):
        self.row = row
        self.serve_anyway = False
        self.requests = []
        self._server = None

    def __enter__(self):
        center = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                approval_id = self.path.rsplit("/", 1)[-1]
                center.requests.append(approval_id)
                row = center.row
                hit = bool(row) and self.path == "/api/launch-approvals/" + row["approval_id"] \
                    and (row.get("tenant_id") == center.TENANT or center.serve_anyway)
                body = json.dumps(row if hit else {"error": "approval_not_found"}).encode()
                self.send_response(200 if hit else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        return False

    def env(self):
        return {"MISSION_CONTROL_URL": "http://127.0.0.1:%d" % self._server.server_port,
                "MC_API_TOKEN": "fixture-token", "COMPANY_SLUG": "fixture-company",
                "MC_TENANT_REGISTRY_JSON": json.dumps({"cc.example.test": {"tenantId": self.TENANT, "kind": "self"}})}

def approval_env(tmp, center, **extra):
    """os.environ for one paid-picture test: one loopback Command Center, this box's account, no real box config."""
    keep = {k: v for k, v in os.environ.items()
            if k not in ("MISSION_CONTROL_URL", "MC_API_TOKEN", "COMPANY_SLUG", "MC_TENANT_REGISTRY_JSON",
                         "MC_TENANT_PUBLIC_URL", "MC_TENANT_ID", "GHL_LOCATION_ID", "GHL_LOCATION_ID_FILE")}
    keep.update({"HOME": str(tmp), "GHL_LOCATION_ID": "boxAccount0001", **center.env(), **extra})
    return keep

def paid_row(page_sha, approval_id="approval-1", *, location="boxAccount0001", slot="IMG-001",
             action="picture.remake", kind="paid_asset_budget", tenant=ApprovalCenter.TENANT,
             revoked=False, expires_in=3600, scope=None, plan_hash=None):
    """One paid-picture approval row as Command Center stores and serves it."""
    if scope is None:
        scope = json.dumps({"location_id": location, "action": action, "object_key": slot}, separators=(",", ":"))
    return {"approval_id": approval_id, "tenant_id": tenant, "client_identity_ref": "fixture-owner",
            "kind": kind, "plan_hash": "sha256:" + (plan_hash or page_sha), "scope": scope,
            "cap_minor": 2500, "currency": "USD",
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(),
            "revoked": revoked, "source_message_ref": "approval-request:req-1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "location_id": location, "action": action, "object_key": slot,
            "approver": "fixture-owner", "verification_class": "authenticated_platform_record"}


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

    def repair(self, *args, plan=None, extra_env=None, patch_render=True, reviewer=True):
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
                    code = visual_repair.main([str(self.run_dir), *[str(a) for a in args]])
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

    def records(self):
        """{file: its status} of every JSON record of a look and of its repairs."""
        private = self.run_dir / "private"
        return {path.relative_to(private).as_posix(): json.loads(path.read_text(encoding="utf-8")).get("status")
                for name in ("visual-check", "repairs") for path in sorted((private / name).rglob("*.json"))}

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

    def assert_version_markers_equal(self, root):
        head = re.search(r"^## \[?(\d+(?:\.\d+)+)", (root / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        markers = {**test_version_lockstep.stamps(root), "CHANGELOG.md": head and head.group(1)}
        self.assertEqual(len(set(markers.values())), 1, markers)

    def test_d16_a6_the_four_version_markers_are_equal(self):
        self.assert_version_markers_equal(ROOT)

    def test_d16fu2_a7_a_version_marker_that_differs_is_seen(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        names = ("VERSION", "skill-version.txt", "SKILL.md", "CHANGELOG.md")
        for changed in names:
            with self.subTest(changed=changed), tempfile.TemporaryDirectory(prefix="d16-") as tmp:
                for name in names:
                    text = (ROOT / name).read_text(encoding="utf-8")
                    (Path(tmp) / name).write_text(
                        text.replace(version, "0.0.1", 1) if name == changed else text, encoding="utf-8")
                with self.assertRaises(AssertionError):
                    self.assert_version_markers_equal(Path(tmp))

    def test_d16fu2_a5_the_999_route_section_says_the_installer_provides_caf(self):
        text = " ".join((ROOT / "repo-integration" / "skill71-999-route-section.md").read_text(encoding="utf-8").split())
        self.assertIn("The 999 installer provides it (N01): `installer-registration/caf/install_caf.py`", text)
        self.assertNotIn("does not provision it", text)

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

    def test_a_page_repaired_to_eight_passes_and_one_under_eight_does_not(self):
        for repaired, status in ((8, "passed"), (7, "blocked")):
            with self.subTest(repaired=repaired):
                fx = self.make()
                code, out = fx.repair(plan=[{"low": {"type": 6}}, {"default": repaired}])
                self.assertEqual((code, fx.report()["status"]), (0 if status == "passed" else 1, status), out)
                self.assertEqual(fx.round_doc(2)["lines_scored"], ["type"])
                self.assertEqual(fx.round_doc(2)["averages"]["1"], round((16 * 9 + repaired) / 17, 4))
                brief = fx.folder() / f"reviewer-brief-round-{fx.report()['stopped_after_round']}.md"
                self.assertIn("leave the average to verify", brief.read_text(encoding="utf-8"))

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

    def test_d16_a5_repairs_keep_copy_equal_and_paid_picture_needs_a_command_center_yes(self):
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
        # a paid picture remake is refused without a Command Center yes and calls nothing
        remake_intent = [{"repair": visual_repair.REMAKE, "section": "1", "defects": ["garbled_word"]}]
        write_json(fx.run_dir / "private" / "approvals" / "paid-picture.json", {
            "approval_id": "approval-1", "kind": "paid_asset_budget", "status": "approved",
            "slot": "IMG-001", "expires_at": "2999-01-01T00:00:00Z", "approved_by": "fixture-owner",
            "location_id": "anotherAccount02", "tenant_id": "other-tenant"})
        with ApprovalCenter() as cc, mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            with self.assertRaises(visual_repair.RepairBlocked):
                visual_repair.apply_remake(fx.run_dir, "1", "approval-1", remake_cmd)
            repairs, _, _ = visual_repair.apply_repairs(fx.run_dir, remake_intent, approval_id="approval-1",
                                                        remake_cmd=remake_cmd)
            self.assertFalse(repairs[0]["applied"])
            self.assertIn("approval", repairs[0]["error"])
            self.assertFalse(marker.exists())
            self.assertFalse((fx.run_dir / "private" / "repairs" / "remake-picture-IMG-001.json").exists())
        # with the owner's yes in Command Center for this account, page and slot, the route runs once
        with ApprovalCenter(paid_row(sha_file(fx.page))) as cc, \
                mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            repairs, _, after = visual_repair.apply_repairs(fx.run_dir, remake_intent, approval_id="approval-1",
                                                            remake_cmd=remake_cmd)
            self.assertTrue(repairs[0]["applied"], repairs)
        self.assertEqual(marker.read_text(encoding="utf-8").split(), ["IMG-001", "approval-1"])
        self.assertEqual(after, before)
        self.assertEqual(sha_file(fx.run_dir / "copy" / "public-copy.md"), copy_before)

    def test_d16_a5_paid_approval_must_be_approved_current_and_for_the_slot(self):
        fx = self.make()
        page_sha = sha_file(fx.page)

        def found(approval_id, slot="IMG-001"):
            """What recorded_paid_approval unlocks for this approval id and picture."""
            return visual_repair.recorded_paid_approval(fx.run_dir, approval_id, slot)

        with ApprovalCenter(paid_row(page_sha)) as cc, \
                mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            got = found("approval-1")
            self.assertIsNotNone(got)
            self.assertEqual(got["approval_id"], "approval-1")
            self.assertIsNone(found("approval-1", "IMG-002"))  # another picture
            self.assertIsNone(found("approval-2"))            # no such record
            self.assertIsNone(found(None))                    # no id, no yes
            self.assertIsNone(found("approval-1", None))
            for bad in (
                    paid_row(page_sha, location="anotherAccount02"),       # another account
                    paid_row(page_sha, plan_hash="cd" * 32),               # the page changed
                    paid_row(page_sha, kind="publish"),                    # another kind
                    paid_row(page_sha, expires_in=-60),                    # run out
                    paid_row(page_sha, revoked=True),                      # taken back
                    paid_row(page_sha, scope="approved, yes, IMG-001"),    # chat words are nobody's account
                    paid_row(page_sha, scope='{"location_id":123,"action":"picture.remake","object_key":"IMG-001"}'),
                    paid_row(page_sha, scope=""),                          # nothing granted
                    paid_row(page_sha, tenant="other-tenant")):            # another company, served anyway
                if bad["tenant_id"] != ApprovalCenter.TENANT:
                    cc.serve_anyway = True
                else:
                    cc.serve_anyway = False
                cc.row = bad
                with self.subTest(bad=bad):
                    self.assertIsNone(found("approval-1"))
        # a hand-made record in the run folder never helps: only Command Center counts
        write_json(fx.run_dir / "private" / "approvals.json", [paid_row(page_sha, approval_id="local-1")])
        write_json(fx.run_dir / "intake.json", {"design_system": 2, "paid_picture_approval": paid_row(page_sha)})
        with ApprovalCenter() as cc, mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            self.assertIsNone(found("local-1"))
            self.assertIsNone(found("approval-1"))
        # an unreachable Command Center is never a yes
        with ApprovalCenter(paid_row(page_sha)) as cc, \
                mock.patch.dict(os.environ, approval_env(self.tmp, cc, MISSION_CONTROL_URL="http://127.0.0.1:1"), clear=True):
            self.assertIsNone(found("approval-1"))

    def test_d16_a5_a_remake_with_no_approval_id_is_blocked(self):
        fx = self.make()
        write_json(fx.run_dir / "private" / "approvals" / "one.json", paid_row(sha_file(fx.page), approval_id="approval-a1"))
        marker = self.tmp / "remake-ran.txt"
        command = shlex.join([EXEC, "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).touch()", str(marker)])
        for approval_id in (None, ""):
            with self.subTest(approval_id=approval_id):
                with self.assertRaises(visual_repair.RepairBlocked):
                    visual_repair.apply_remake(fx.run_dir, "1", approval_id, command)
                self.assertFalse(marker.exists())
                self.assertFalse((fx.run_dir / "private" / "repairs").exists())
        repairs, _, _ = visual_repair.apply_repairs(  # as main() calls it without --paid-picture-approval
            fx.run_dir, [{"repair": visual_repair.REMAKE, "section": "1", "defects": ["garbled_word"]}],
            remake_cmd=command)
        self.assertEqual((repairs[0]["applied"], repairs[0].get("blocked")), (False, True), repairs)
        self.assertFalse(marker.exists())
        with ApprovalCenter(paid_row(sha_file(fx.page), approval_id="approval-a1")) as cc, \
                mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            self.assertTrue(visual_repair.apply_remake(fx.run_dir, "1", "approval-a1", command)["applied"])
        self.assertTrue(marker.exists())

    def test_d16fu7_a2_a_revoked_approval_never_unlocks_a_remake(self):
        fx = self.make()
        page_sha = sha_file(fx.page)
        marker = self.tmp / "remake-ran.txt"
        command = shlex.join([EXEC, "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).touch()", str(marker)])
        with ApprovalCenter(paid_row(page_sha, approval_id="approval-a1", revoked=True)) as cc, \
                mock.patch.dict(os.environ, approval_env(self.tmp, cc), clear=True):
            self.assertIsNone(visual_repair.recorded_paid_approval(fx.run_dir, "approval-a1", "IMG-001"))
            with self.assertRaises(visual_repair.RepairBlocked):
                visual_repair.apply_remake(fx.run_dir, "1", "approval-a1", command)
            self.assertFalse(marker.exists())
            repairs, _, _ = visual_repair.apply_repairs(
                fx.run_dir, [{"repair": visual_repair.REMAKE, "section": "1", "defects": ["garbled_word"]}],
                approval_id="approval-a1", remake_cmd=command)
            self.assertEqual((repairs[0]["applied"], repairs[0].get("blocked")), (False, True), repairs)
            self.assertFalse(marker.exists())
            self.assertFalse((fx.run_dir / "private" / "repairs").exists())
            # a current unrevoked yes for the same picture still works
            cc.row = paid_row(page_sha, approval_id="approval-a2")
            self.assertEqual(visual_repair.recorded_paid_approval(fx.run_dir, "approval-a2", "IMG-001")["approval_id"], "approval-a2")
            self.assertTrue(visual_repair.apply_remake(fx.run_dir, "1", "approval-a2", command)["applied"])
            self.assertTrue(marker.exists())


class ReviewerSessionTest(FixtureCase):
    """D16FU2: the reviewer really starts, in a session of its own that the records name."""

    def setUp(self):
        self.machine = Path(tempfile.mkdtemp(prefix="d16-machine-")).resolve()
        self.addCleanup(shutil.rmtree, self.machine, True)
        program = self.machine / "program.py"
        program.write_text(PROGRAM_SCRIPT, encoding="utf-8")
        (self.machine / "bin").mkdir()
        for name in ("claude", "openclaw"):
            path = self.machine / "bin" / name
            path.write_text(f'#!/bin/sh\nexec {shlex.quote(EXEC)} {shlex.quote(str(program))} {name} "$@"\n',
                            encoding="utf-8")
            path.chmod(0o755)

    def look(self, fx, *args, plan=({"default": 9},), **env):
        """One visual_repair run by the built-in route; the only programs on its PATH are the stand-ins."""
        return fx.repair(*args, plan=list(plan), reviewer=False, extra_env={
            "PATH": str(self.machine / "bin"), "SKILL71_TEST_MACHINE": str(self.machine),
            "SKILL71_TEST_REVIEWER": str(fx.reviewer_script), **env})

    def started(self, name="claude"):
        path = self.machine / f"{name}.sessions"
        return path.read_text(encoding="utf-8").split() if path.is_file() else []

    def reviewers(self, fx, stage="responsive-html"):
        """{look number: reviewer_session} of the receipts on disk."""
        found = {}
        for path in sorted((fx.run_dir / "private" / "reviews" / stage).glob("visual-check-*.review.json")):
            receipt = json.loads(path.read_text(encoding="utf-8"))
            self.assertIs(receipt["independent_review"], True)
            self.assertNotEqual(receipt["reviewer_session"], receipt["author_session"])
            found[int(path.name[len("visual-check-")])] = receipt["reviewer_session"]
        return found

    def test_d16fu2_a1_claude_starts_because_the_session_id_is_a_uuid(self):
        for runtime in ("claude-nine", "claude-code"):
            with self.subTest(runtime=runtime):
                code, out = self.look(self.make(), "--runtime", runtime)
                self.assertEqual(code, 0, out)
        # the default route: no runtime is named and the builder is a Claude Code session itself
        fx, builder = self.make(), str(uuid.uuid4())
        code, out = self.look(fx, OPENCLAW_SESSION_ID="", CLAUDE_CODE_SESSION_ID=builder)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.started()), 3)
        self.assertEqual([str(uuid.UUID(x)) for x in self.started()], self.started())
        self.assertNotIn(builder, self.started())
        self.assertEqual(set(self.reviewers(fx).values()), {self.started()[-1]})

    def test_d16fu2_a2_every_start_on_one_machine_has_its_own_id(self):
        first, second = self.make(), self.make()
        low = {"low": {"type": 7}, "reason": "In section 1 the type is too small and tightly set."}
        code, out = self.look(first, "--runtime", "claude-nine", plan=[low, {"default": 9}])  # two rounds
        self.assertEqual(code, 0, out)
        code, out = self.look(second, "--runtime", "claude-nine", plan=[{"crash": True}])
        self.assertEqual((code, second.round_doc(1)["status"]), (1, "no_sight"), out)
        code, out = self.look(second, "--runtime", "claude-nine")  # the same round of the same page again
        self.assertEqual(code, 0, out)
        for fx in (first, second):  # the other stage
            flat(fx.run_dir / "ghl-install-test" / "evidence" / "mobile.png", 390, 1000)
            flat(fx.run_dir / "ghl-install-test" / "evidence" / "desktop.png", 1440, 1000)
            code, out = self.look(fx, "--live", "--runtime", "claude-nine")
            self.assertEqual(code, 0, out)
        self.assertEqual(len(self.started()), 7, "the one that stopped was followed by a second")
        self.assertEqual(len(set(self.started())), 7)

    def test_d16fu2_a2_a3_the_third_look_is_a_new_start_and_the_record_and_receipts_name_both(self):
        fx = self.make()
        code, out = self.look(fx, "--runtime", "claude-nine", plan=[{"averages": {"1": 9.8, "2": 8, "3": 8.6}}])
        self.assertEqual(code, 0, out)
        self.assertEqual(fx.round_doc(1)["counted"], [3])
        self.assertEqual(len(set(self.started())), 2)
        self.assertEqual(fx.round_doc(1)["reviewer_sessions"], self.started())
        one, two = self.started()
        self.assertEqual(self.reviewers(fx), {1: one, 2: one, 3: two})
        self.assertIn("visual-check-1 and visual-check-2 are another session's: leave them as they are.",
                      (fx.folder() / "reviewer-brief-round-1-third.md").read_text(encoding="utf-8"))

    def test_d16fu2_a3_the_new_id_is_never_the_builders(self):
        builder, other = str(uuid.uuid4()), str(uuid.uuid4())
        template = visual_repair.reviewer_template(mock.Mock(reviewer_cmd=None, runtime="claude-nine"))
        with mock.patch.object(visual_repair.uuid, "uuid4", side_effect=[builder, other]):
            self.assertEqual(visual_repair.reviewer_session_id("responsive-html", 1, builder.upper(), template), other)

    def test_d16fu2_a4_openclaw_keeps_the_readable_name_for_the_whole_round(self):
        name = "skill71-look-responsive-html-r1"
        older = "Usage: openclaw agent [options]\n  --message-file <path>\n  --local"
        for nth, env in enumerate(({}, {"OPENCLAW_OLDER_HELP": older}), 1):  # beside the Gateway, then before 2026.8.1
            with self.subTest(env=env):
                fx = self.make()
                code, out = self.look(fx, "--runtime", "openclaw", plan=[{"averages": {"1": 9.8, "2": 8, "3": 8.6}}], **env)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.started("openclaw"), [name, name] * nth)
                self.assertEqual(fx.round_doc(1)["reviewer_sessions"], [name, name])
                self.assertEqual(self.reviewers(fx), {1: name, 2: name, 3: name})
                self.assertNotIn("another session's",
                                 (fx.folder() / "reviewer-brief-round-1-third.md").read_text(encoding="utf-8"))

    def test_the_second_reviewer_and_its_third_look_have_sessions_of_their_own(self):
        plan = [{"misread": 1, "averages": {"1": 9.8, "2": 8, "3": 8.6}}]
        for runtime, program in (("claude-nine", "claude"), ("openclaw", "openclaw")):
            with self.subTest(runtime=runtime):
                fx = self.make()
                code, out = self.look(fx, "--runtime", runtime, plan=plan)
                self.assertEqual(code, 0, out)
                first, second, third = self.started(program)
                self.assertNotEqual(first, second)
                self.assertEqual(third == second, program == "openclaw", "claude never takes an id twice")
                self.assertEqual(fx.round_doc(1)["reviewer_sessions"], [first, second, third])
                self.assertEqual(self.reviewers(fx), {1: second, 2: second, 3: third})
                self.assertEqual("another session's" in (fx.folder() / "reviewer-brief-round-1-third.md").read_text(encoding="utf-8"),
                                 program == "claude")

    def test_a_third_look_whose_reasons_are_refused_is_asked_for_them_once_more_too(self):
        plan = [{"averages": {"1": 9.8, "2": 8, "3": 8.6}, "reason_3": NO_PLACE, "again": {"reason_3": PLACE}}]
        for runtime, program in (("claude-nine", "claude"), ("openclaw", "openclaw")):
            with self.subTest(runtime=runtime):
                fx = self.make()
                code, out = self.look(fx, "--runtime", runtime, plan=plan)
                self.assertEqual((code, fx.round_doc(1)["counted"]), (0, [3]), out)
                self.assertEqual(fx.round_doc(1)["reviewer_sessions"], self.started(program))
                self.assertEqual(self.reviewers(fx)[3], self.started(program)[-1])

    def test_an_openclaw_that_can_start_no_reviewer_says_so(self):
        code, out = self.look(self.make(), "--runtime", "openclaw", OPENCLAW_OLDER_HELP="Usage: openclaw agent [options]")
        self.assertEqual((code, self.started("openclaw")), (1, []), out)
        self.assertIn("update OpenClaw to 2026.8.1 or newer", out)

    def test_d16fu2_a4_a_custom_command_keeps_the_readable_name(self):
        name = "skill71-look-responsive-html-r1"
        keep_name = shlex.quote('printf %s "$1" > "$0"; shift; exec "$@"')
        for by_flag in (True, False):
            with self.subTest(by_flag=by_flag):
                fx = self.make()
                seen = self.tmp / "session.txt"
                command = f"/bin/sh -c {keep_name} {shlex.quote(str(seen))} {{session}} {fx.reviewer_cmd()}"
                args, env = (["--reviewer-cmd", command], {}) if by_flag else ([], {"SKILL71_REVIEWER_CMD": command})
                code, out = self.look(fx, *args, SKILL71_RUNTIME="claude-nine", **env)
                self.assertEqual(code, 0, out)
                self.assertEqual(seen.read_text(encoding="utf-8"), name)
                self.assertEqual(fx.round_doc(1)["reviewer_sessions"], [name])
                self.assertEqual(self.reviewers(fx), {1: name, 2: name})


class SecondReviewerTest(FixtureCase):
    """One misread code word does not end a build, and no packet takes a second try."""

    def words(self, fx):
        """[(round, word)] of every reviewer that was started, in order."""
        return [tuple(line.split(":")) for line in fx.plan_path.with_name("words.txt").read_text().splitlines()]

    def test_a_word_misread_once_in_any_round_brings_a_second_reviewer_with_a_new_word(self):
        for wrong in (1, 2, 3):
            with self.subTest(round=wrong):
                fx, plan = self.make(), [dict(TYPE_TOO_SMALL), dict(TYPE_TOO_SMALL), {"default": 9}]
                plan[wrong - 1]["misread"] = 1
                code, out = fx.repair(plan=plan)
                self.assertEqual((code, fx.round_doc(3)["status"]), (0, "passed"), out)
                words = self.words(fx)
                self.assertEqual([n for n, _ in words], sorted(["1", "2", "3", str(wrong)]))
                self.assertEqual(len({word for _, word in words}), 4, "every start has a word of its own")
                self.assertEqual([len(set(fx.round_doc(n)["reviewer_sessions"])) for n in (1, 2, 3)],
                                 [2 if n == wrong else 1 for n in (1, 2, 3)])
                self.assertEqual(fx.round_doc(3)["lines_scored"], ["type"], "the new packet asks for the same lines")
                self.assertEqual(len(fx.round_doc(3)["scores"]["1"]), 17, "and the other lines keep their scores")

    def test_a_second_misread_word_ends_the_look_with_no_score(self):
        for wrong in (1, 3):
            with self.subTest(round=wrong):
                fx, plan = self.make(), [dict(TYPE_TOO_SMALL) for _ in range(3)]
                plan[wrong - 1]["misread"] = 99
                code, out = fx.repair(plan=plan)
                self.assertEqual((code, fx.report()["status"]), (1, "no_sight"), out)
                self.assertEqual([n for n, _ in self.words(fx)].count(str(wrong)), 2)
                self.assertEqual((fx.round_doc(wrong)["scores"], fx.round_doc(wrong)["averages"]), ({}, {}))
                self.assertIn("no model here can see pictures", out)

    def test_a_reviewer_that_sees_and_stops_before_a_score_is_followed_once_too(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9, "stops": 1}])
        self.assertEqual((code, len(self.words(fx))), (0, 2), out)
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9, "stops": 99}])
        self.assertEqual((code, len(self.words(fx)), fx.report()["status"]), (1, 2, "refused"), out)

    def test_a_score_that_was_given_stands(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 6, "ends_after": 1}])
        self.assertEqual((code, fx.report()["status"], len(self.words(fx))), (1, "blocked", 6), out)
        self.assertEqual(fx.round_doc(1)["scores"]["1"]["type"], 6, "the 6 the first look gave still stands")

    def test_a_reviewer_that_fails_in_the_second_look_is_finished_by_a_fresh_one_and_the_first_marks_stay(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9, "ends_after": 1, "change_first": 2}])
        self.assertEqual((code, fx.report()["status"]), (0, "passed"), out)
        starts = [round_no for round_no, _ in self.words(fx)]
        self.assertEqual(starts, ["1", "1"], "two starts in the round: the first look, then only the missing second")
        reviews = fx.run_dir / "private" / "reviews" / "responsive-html"
        first = json.loads((reviews / "visual-check-1.review.json").read_text(encoding="utf-8"))
        second = json.loads((reviews / "visual-check-2.review.json").read_text(encoding="utf-8"))
        self.assertEqual((first["reviewer_session"], second["reviewer_session"]),
                         ("skill71-look-responsive-html-r1", "skill71-look-responsive-html-r1-second"))
        self.assertEqual(fx.round_doc(1)["reviewer_sessions"],
                         ["skill71-look-responsive-html-r1", "skill71-look-responsive-html-r1-second"])
        self.assertEqual({one["score"] for one in first["criteria"].values()}, {9},
                         "the first marks are the ones it wrote, not the ones the fresh reviewer tried to put there")
        self.assertEqual(sha_file(reviews / "visual-check-1.review.json"),
                         (fx.plan_path.with_name("first-before.txt")).read_text(encoding="utf-8").strip(),
                         "visual-check-1 is byte for byte what the first session wrote")

    def test_the_fresh_reviewer_is_asked_once_and_no_more(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9, "ends_after": 1, "stop_at": [2]}])
        self.assertEqual((code, fx.report()["status"], len(self.words(fx))), (1, "refused", 2), out)
        self.assertIn("visual-check-2 is missing", out)
        self.assertEqual(fx.round_doc(1)["reviewer_sessions"],
                         ["skill71-look-responsive-html-r1", "skill71-look-responsive-html-r1-second"])


NO_PLACE = "The whole thing is clean, readable and clearly made for this very test."
PLACE = "The top-of-page picture is clean, readable and clearly made for this test."


class ReasonsOnceMoreTest(FixtureCase):
    """A page was thrown out with every line at 8 or more, because one reason said "top-of-page"."""

    def receipts(self, fx):
        return [json.loads(path.read_text()) for path in sorted((fx.run_dir / "private/reviews/responsive-html").glob("visual-check-*.review.json"))]

    def test_a_reader_whose_reasons_alone_are_refused_writes_them_once_more(self):
        fx = self.make()
        code, out = fx.repair(plan=[{"default": 9, "reason": NO_PLACE, "again": {"reason": PLACE}}])
        self.assertEqual((code, fx.round_doc(1)["status"]), (0, "passed"), out)
        self.assertEqual({one["note"] for receipt in self.receipts(fx) for one in receipt["criteria"].values()}, {PLACE})
        self.assertEqual({score for sheet in fx.round_doc(1)["scores"].values() for score in sheet.values()}, {9})
        brief = (fx.folder() / "reviewer-brief-round-1-reasons.md").read_text(encoding="utf-8")
        self.assertIn('{"visual-check-1": {"first_impression": "its reason names no place on the page', brief)
        self.assertNotIn("Score every line", brief)

    def test_a_low_score_with_a_refused_reason_is_still_a_low_score(self):
        fx = self.make()
        code, out = fx.repair(plan=[{**TYPE_TOO_SMALL, "reason": NO_PLACE, "again": {"reason": PLACE}}])
        self.assertEqual((code, fx.round_doc(1)["status"], fx.report()["status"]), (1, "failed", "blocked"), out)

    def test_a_reason_that_is_still_refused_ends_the_look_and_no_mark_moves(self):
        for again in ({}, {"reason": PLACE, "default": 10}, {"reason": PLACE, "auto": ["garbled_word"]}):
            with self.subTest(again=again):
                fx = self.make()
                code, out = fx.repair(plan=[{"default": 9, "reason": NO_PLACE, "again": again}])
                self.assertEqual((code, fx.report()["status"]), (1, "refused"), out)
                self.assertEqual(out.count("REASONS round 1: asked once more for visual-check-1, visual-check-2"), 1, out)
                self.assertEqual(len(fx.round_doc(1)["reviewer_sessions"]), 2)
                self.assertEqual({(one["score"], one["note"]) for receipt in self.receipts(fx) for one in receipt["criteria"].values()}, {(9, NO_PLACE)})


class EarlierRunTest(FixtureCase):
    """D16FU3: what an earlier run recorded in the same run folder never counts for this run."""

    def passed_before(self):
        fx = self.make()
        code, out = fx.repair(**TWO_ROUNDS)
        self.assertEqual((code, fx.round_doc(1)["status"], fx.round_doc(2)["status"]), (0, "failed", "passed"), out)
        return fx

    def test_d16fu3_a1_a_reviewer_that_never_answers_leaves_only_its_own_records(self):
        fx = self.passed_before()
        code, out = fx.repair(**SILENT)
        self.assertEqual(code, 1, out)
        self.assertEqual(fx.records(), {
            "visual-check/responsive-html/packet.json": None,
            "visual-check/responsive-html/result.json": "no_sight",
            "visual-check/responsive-html/round-1.json": "no_sight",
            "repairs/responsive-html/report.json": "no_sight"})

    def test_d16fu3_a2_a_run_that_stops_before_its_first_round_leaves_no_old_pass(self):
        def gone(fx):
            (fx.run_dir / "conversion-plan.json").unlink()

        def switched_off(fx):
            write_json(fx.run_dir / "intake.json", {"page_kind": "sales"})

        for name, change, how, wanted in (
                ("the packet is refused", gone, {}, 1),
                ("the builder is unknown", None, {"extra_env": {"OPENCLAW_SESSION_ID": ""}}, 1),
                ("no reviewer is configured", None, {"reviewer": False, "extra_env": {"SKILL71_RUNTIME": "other"}}, 1),
                ("design system 2 is switched off", switched_off, {}, 0)):
            with self.subTest(name):
                fx = self.passed_before()
                if change:
                    change(fx)
                code, out = fx.repair(**how)
                self.assertEqual(code, wanted, out)
                self.assertNotIn("passed", fx.records().values())

    def test_d16fu3_a2_a_crash_before_the_first_round_leaves_no_old_pass(self):
        fx = self.passed_before()
        with mock.patch.object(visual_repair, "make_packet", side_effect=RuntimeError("TEST-ONLY crash")), \
                self.assertRaises(RuntimeError):
            fx.repair()
        self.assertEqual(fx.records(), {})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(visual_check.main(["verify", str(fx.run_dir)]), 1)
        self.assertIn("there is no packet for this look", out.getvalue())

    def test_d16fu3_a2_old_records_that_cannot_be_removed_stop_the_run_as_an_error(self):
        fx = self.passed_before()
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("TEST-ONLY")):
            code, out = fx.repair()
        self.assertEqual(code, 2, out)  # 0 and 1 would send a caller to the old records
        self.assertIn("could not be removed", out)

    def test_d16fu3_a4_the_new_runs_own_rounds_all_stay_in_order(self):
        fx = self.passed_before()
        code, out = fx.repair(plan=[TYPE_TOO_SMALL] * 3)
        self.assertEqual(code, 1, out)
        rounds = [fx.round_doc(number) for number in (1, 2, 3)]
        self.assertEqual([(r["round"], r["status"]) for r in rounds], [(1, "failed"), (2, "failed"), (3, "blocked")])
        self.assertEqual([len(r["reviewer_sessions"]) for r in rounds], [1, 1, 1])
        self.assertTrue(any("type is 7" in line for line in fx.report()["failing_lines"]))


@unittest.skipUnless(ENGINE_RIG.is_file(), "Skill 86 is not in this tree")
class EngineReaderTest(FixtureCase):
    """D16FU3-A3: Skill 86's own reader and its two callers, on the folder the real repair loop leaves."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("d16_f22_rig", ENGINE_RIG)
        f22 = self.f22 = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(f22)
        fx = self.make()

        class Host(f22.ScriptedSkill71Host):
            def _write_look(self, run_dir, look_only):  # the rig's scripted look: here the real loop runs
                return self._answer(*fx.repair(**self.next_look))

        self.rig = f22.Rig(self, host_class=Host)
        fx.run_dir = Path(self.rig.host.run_folder(f22.CLIENT, f22.RUN))
        write_json(fx.run_dir / "conversion-plan.json", {"schema": "TEST-ONLY plan", "temperature": "cold"})

    def look(self, how):
        """(page.build's look, page.check's look, the rounds the reader finds after each), as (says passed, status)."""
        self.rig.host.next_look = how
        build = self.f22.fresh_command("page.build")
        build["inputs"]["page_kind"] = "sales"
        read = sys.modules["ufa.adapters.skill71.skill71"].read_look_reports
        found = []
        for command in (build, self.f22.fresh_command("page.check")):
            result = self.rig.adapter.handle(command)
            details = result["details"] or {}
            receipt = details.get("look_receipt") or {}
            found.append((result["state"] == "done" and details.get("passed", True), receipt.get("status")))
            found.append([item["doc"]["status"] for item in
                          read(self.rig.host, self.f22.CLIENT, self.f22.RUN, "responsive-html")])
        return found

    def test_d16fu3_a3_a_real_pass_is_reported_and_an_old_one_is_not(self):
        real = [(True, "passed"), ["failed", "passed"]] * 2
        self.assertEqual(self.look(TWO_ROUNDS), real)
        self.assertEqual(self.look(SILENT), [(False, "no_sight"), ["no_sight"]] * 2)
        self.assertEqual(self.look(TWO_ROUNDS), real)
        self.assertEqual(self.look({"extra_env": {"OPENCLAW_SESSION_ID": ""}}), [(False, None), []] * 2)  # no packet


if __name__ == "__main__":
    unittest.main(verbosity=2)
