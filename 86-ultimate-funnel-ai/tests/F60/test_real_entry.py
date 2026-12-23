"""F60FU2: one client walked through the run script alone, the way an agent types it.

Every step is a process of its own, started from the skill folder on a scratch box: connect, campaign.start, page.build,
page.install, and one payment counted twice. The test holds no engine, so only the store and the workspace on disk carry
the campaign from one command to the next, and it reads both only after a command has ended.

Real: the run script, the composition, the OpenClaw host, the store, Skill 71's write_intake.py and assemble_page.py, and
Skill 6's page classifier, lane chooser and id record. Played by small files in the box's own skill folders, because they
are the client's account, a browser or a second model: Skill 6's browser steps, and Skill 71's three measured checks and its look.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parents[1]
ENGINE, REPO = TESTS.parent, TESTS.parents[1]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.store import Store  # noqa: E402

CLIENT, RUN, LOCATION, PAGE = "client-a", "run-a", "location-a", "run-a:solo:A"
OWNER = "Fixture Own Your Week"  # the client's business: the design fixture's brand is filed under it, not under the client id
FIXTURE = REPO / "shared-utils/signature_launch/design/version_b/tests/support.py"
SKILL71, SKILL6 = "71-blackceo-signature-page", "06-ghl-install-pages"

# A measured check needs a browser. The two that read the client's brand still open it: the page check the file it is
# handed, the design check the one Skill 71's own resolver picks.
PASSES = "print('PASS')\n"
BRANDED = "import sys\nopen(sys.argv[sys.argv.index('--brand') + 1]).close()\n" + PASSES
RESOLVED = "import sys, brand_colors\nopen(brand_colors.brand_path(sys.argv[1])).close()\n" + PASSES
LOOK = '''import json, sys
from pathlib import Path
look = Path(sys.argv[1]) / "private/visual-check/responsive-html"
for role, width in (("full-390", 390), ("full-1440", 1440)):
    (look / "render" / role).mkdir(parents=True, exist_ok=True)
    (look / "render" / role / f"{width}.png").write_bytes(b"\\x89PNG " + role.encode())
(look / "round-1.json").write_text(json.dumps({"status": "passed", "average": 8.8, "failing_lines": [], "automatic_fails": []}))
'''
# The client's account. It writes down each thing it is asked, and answers as F25's stand-in does.
ACCOUNT = f'''import json, sys
from pathlib import Path
sys.path.insert(0, {str(TESTS / "F25")!r})
from _fake_skill6 import FakeSkill6
ASKED = Path(__file__).parent / "asked.jsonl"
def asked():
    return [json.loads(line) for line in ASKED.read_text().splitlines()] if ASKED.is_file() else []
def answer(operation, inputs, input_dir):
    code = (Path(input_dir) / inputs["file"]).read_text(encoding="utf-8") if "file" in inputs else None
    with ASKED.open("a") as book:
        book.write(json.dumps({{"operation": operation, "inputs": inputs, "code": code}}) + "\\n")
    return FakeSkill6()._recipe({{"operation": operation, "inputs": inputs, "input_dir": input_dir}}, None)
'''
RECIPES = '''from account import answer
def run_recipe(operation, inputs, probes, evidence_root, input_dir=None):
    return answer(operation, inputs, input_dir)
'''
PROBE = '''from account import FakeSkill6
def run_probe():
    return FakeSkill6().raw_probe
'''
SESSION = '''import contextlib
@contextlib.contextmanager
def _live_browser_session(name):
    yield name
'''
# The browser that reads the draft back shows exactly the code the account was given; the adapter's own read-back judges it.
BROWSER = f'''import shlex, sys
from pathlib import Path
from account import asked
import importlib.util
spec = importlib.util.spec_from_file_location("real_ghl_builder", {str(REPO / SKILL6 / "tools/ghl_builder.py")!r})
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
strip_non_visible_html = real.strip_non_visible_html
def render_check(url, marker, run_dir, step):
    served = Path(run_dir) / "render/served.html"
    served.write_text("".join(one["code"] or "" for one in asked()), encoding="utf-8")
    return {{"ok": marker in strip_non_visible_html(served.read_text(encoding="utf-8")), "http": 200, "render_errors": [], "dom_path": str(served)}}
def browser_cmd(*argv):
    return shlex.join([sys.executable, "-c", "import sys; open(sys.argv[1], 'wb').write(b'PNG')", argv[-1]])
'''


class TestARealClientsWalk(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="ufa-f60-entry-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.box, self.run_dir = self.folder / "box", self.folder / "box/workspace/runs" / CLIENT / RUN
        (self.folder / "home").mkdir()
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.folder / "home"),
                    "OPENCLAW_ROOT": str(self.box), "PYTHONDONTWRITEBYTECODE": "1"}
        self.lay(f"{SKILL71}/scripts", {"validate_page.py": BRANDED, "validate_design.py": RESOLVED, "visual_repair.py": LOOK})
        self.lay("shared-utils/signature_launch/design/conversion", {"conversion_check.py": PASSES})
        self.lay(f"{SKILL6}/tools", {"account.py": ACCOUNT, "capability_probe.py": PROBE, "ghl_verify.py": SESSION, "ghl_builder.py": BROWSER})
        self.lay(f"{SKILL6}/tools/playwright_recipes", {"host.py": RECIPES})

    def lay(self, folder, played):
        """One folder of a skill as it stands on the box: the repository's own files, but for the few that are played."""
        here = self.box / "skills" / folder
        here.mkdir(parents=True)
        for name, text in played.items():
            (here / name).write_text(text, encoding="utf-8")
        for real in (REPO / folder).iterdir():
            if real.is_file() and real.name not in played:
                (here / real.name).symlink_to(real)

    def answered_intake(self):
        """What the client's answers and Skill 71's earlier stages leave in the run: the design fixture, and the photo itself."""
        with mock.patch.object(sys, "path", list(sys.path)):
            spec = importlib.util.spec_from_file_location("f60fu2_design_fixture", FIXTURE)
            support = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(support)
            fixture = support.Fixture(self.run_dir)
        fixture.write("intake.json", {**fixture.intake, "brand_owner": OWNER})  # a client's intake names its business; the fixture's does not
        photo = self.run_dir / fixture.brand["founder_photos"]
        photo.parent.mkdir(parents=True, exist_ok=True)
        photo.write_bytes(b"\x89PNG\r\n\x1a\nphoto")
        return fixture

    # ---- what the agent types -----------------------------------------------------------------------------
    def typed(self, *words):
        """One command, in a process of its own: it exits 0 and prints one JSON line, which is handed back."""
        done = subprocess.run([sys.executable, "-m", "ufa.campaign.commands.run", *words], cwd=ENGINE, env=self.env,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual((0, 1, ""), (done.returncode, len(done.stdout.splitlines()), done.stderr), done.stdout)
        return json.loads(done.stdout)

    def file(self, name, content):
        path = self.folder / name
        path.write_text(json.dumps(content), encoding="utf-8")
        return str(path)

    def ask(self, action, inputs):
        said = records.check("result", self.typed("--client", CLIENT, "--run", RUN, "--action", action, "--inputs-file",
                                                  self.file(f"{action}.json", inputs)))
        self.assertEqual((action, RUN, "done"), (said["action"], said["run_id"], said["state"]), said["message"])
        return said["details"]

    # ---- what is on the disk ------------------------------------------------------------------------------
    def kept(self, kind):
        """The latest revision of every record of one kind, read from the box's store file."""
        return Store(host=OpenClawHost(home=self.box, settings={}), now=None).find(CLIENT, kind)

    def workspace(self, path):
        return (self.box / "workspace" / path).read_bytes()

    def test_a_client_is_walked_from_an_account_to_a_counted_sale_by_the_run_script_alone(self):
        fixture = self.answered_intake()
        brand = (self.run_dir / "private/brand.json").read_bytes()
        self.assertFalse((self.run_dir / "responsive-html").exists(), "no page is laid ready before the walk")

        # the client's one account
        said = self.typed("connect", "--client", CLIENT, "--location", LOCATION, "--domain", "www.example.com",
                          "--timezone", "America/New_York", "--currency", "USD")
        self.assertEqual(("connect", "done", True, LOCATION), (said["word"], said["state"], said["changed"], said["location_id"]))
        self.assertEqual([said["binding_id"]], [binding["binding_id"] for binding in self.kept("binding")])

        # one sentence starts the campaign
        self.assertEqual({"run_id": RUN}, self.ask("campaign.start", {"goal": "Fill the steady week."}))
        self.assertEqual([(RUN, "Fill the steady week.")], [(one["run_id"], one["goal"]) for one in self.kept("campaign")])

        # the page: Skill 71's own intake and assembler, on what the client chose
        built = self.ask("page.build", {
            "page_key": "solo", "page_kind": "sales", "promise_id": "promise-1", "offer_revision": 1, "design_system": 2,
            "visitor_temperature": "cold", "ad_match_brief": None, "form_id": None, "picture_limit": 0, "picture_approval_id": None})
        self.assertEqual(("solo", "A", 1, "passed"), (built["page_key"], built["version"], built["revision"], built["look_receipt"]["status"]))
        [page] = self.kept("page_revision")
        self.assertEqual((PAGE, 1, built["html_file"]), (page["record_id"], page["revision"], page["body"]["html_file"]))
        assembled = fixture.built()["files"]  # the real assembler, asked once more on the same run
        html, paste = self.workspace(page["body"]["html_file"]), self.workspace(page["body"]["paste_ready_file"])
        self.assertEqual(assembled["responsive-html/index.html"], html.decode("utf-8"), "the stored page is the assembler's page")
        self.assertEqual(assembled["responsive-html/page.txt"], paste.decode("utf-8"))
        self.assertEqual(fixture.layout["id"], page["body"]["design_record"]["layout"])
        intake = json.loads((self.run_dir / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(("cold", OWNER, "A", "private/brand.json"),
                         (intake["traffic_temperature"], intake["brand_owner"], intake["design_style"], intake["brand_file"]),
                         "the real intake was written again and kept the client's own business, style and brand file")
        self.assertEqual(brand, (self.run_dir / "private/brand.json").read_bytes())
        for colour in fixture.brand["palette"].values():
            self.assertIn(colour.lower(), html.decode("utf-8").lower(), "the page is drawn in the client's own colours")

        # the draft in the client's Convert & Flow account
        asked = self.box / "skills" / SKILL6 / "tools/asked.jsonl"
        self.assertFalse(asked.exists(), "nothing has reached the account yet")
        draft = self.ask("page.install", {
            "page_key": "solo", "version": "A", "revision": 1, "funnel_id": None, "funnel_name": "Steady week", "page_id": None,
            "page_name": "Solo owners", "path": "/solo", "chooser_file": None,
            "seo": {"title": "The steady week", "description": "Own your week.", "keywords": ["steady week"], "author": "Example Company",
                    "canonical": "https://www.example.com/solo"}})
        self.assertEqual(("funnel-1", "page-1", False), (draft["funnel_id"], draft["page_id"], draft["published"]))
        orders = [json.loads(line) for line in asked.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(["funnels.create", "pages.install_code"], [one["operation"] for one in orders], "each thing was asked for once")
        self.assertEqual({LOCATION}, {one["inputs"]["location_id"] for one in orders})
        self.assertEqual(paste.decode("utf-8"), orders[1]["code"], "the account was given the page that was built")
        [current] = self.kept("skill06_current")
        self.assertEqual((PAGE, 1, "page-1", [hashlib.sha256(paste).hexdigest()]),
                         (current["record_id"], current["body"]["page_revision"], current["body"]["page_id"],
                          [block["sha256"] for block in current["body"]["blocks"]]))
        self.assertEqual([], self.kept("skill06_publish"), "it is a draft: nothing is live")

        # one payment, handed over twice
        payment = self.file("payments.json", [{
            "event_id": "event-1", "source": "stripe", "event_type": "payment", "occurred_at": "2026-01-05T09:10:00Z", "environment": "live",
            "transaction_id": "transaction-1", "contact_id": "contact-a", "status": "succeeded", "amount": {"amount_minor": 9700, "currency": "USD"}}])
        count = ("count", "--client", CLIENT, "--run", RUN, "--kind", "payment", "--file", payment)
        said = self.typed(*count)
        self.assertEqual(("done", 1, 0), (said["state"], said["counted"], said["repeated"]))
        lines = self.kept("assignment_outcome")
        self.assertEqual([("sale", {"amount_minor": 9700, "currency": "USD"})], [(one["outcome_kind"], one["value"]) for one in lines])
        said = self.typed(*count)
        self.assertEqual(("done", 0, 1), (said["state"], said["counted"], said["repeated"]))
        self.assertEqual(lines, self.kept("assignment_outcome"), "the same record again adds nothing")


if __name__ == "__main__":
    unittest.main()
