"""F60FU2: one client walked through the run script alone, the way an agent types it.

Every step is a process of its own, started from the skill folder on a scratch box: connect, campaign.start, page.build,
page.install, and one payment counted twice. The test holds no engine, so only the store and the workspace on disk carry
the campaign from one command to the next, and it reads both only after a command has ended.

Real: the run script, the composition, the OpenClaw host, the store, Skill 71's write_intake.py and assemble_page.py, its
page checks but for what they measure in a browser, and
Skill 6's page classifier, lane chooser and id record. F60FU3 adds the way from a new campaign to a planned page, where the
agent answers for nobody: each decision waits for the owner's yes in Command Center's inbox. Played by small files in the box's own skill folders, because they
are the client's account, a browser or a second model: Skill 6's browser steps, and Skill 71's browser measurements and its look.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
CONVERSION = "shared-utils/signature_launch/design/conversion"

# Skill 71's three page checks are its own, but for what only a browser can measure. The page check is left with its
# comparison of the page's words with the approved copy, and the brand file it is handed.
REAL_CHECKS = f"import sys\nsys.path[:0] = {[str(REPO / SKILL71 / 'scripts'), str(REPO / CONVERSION)]!r}\n"
PAGE_CHECK = REAL_CHECKS + '''import validate_page as real
from pathlib import Path
from conversion_check import flow, read_page
real.load_brand(sys.argv[sys.argv.index("--brand") + 1])
page = real.norm_text(" ".join(flow(read_page(Path(sys.argv[1]).read_text(encoding="utf-8")))))
approved = (Path(sys.argv[sys.argv.index("--run-dir") + 1]) / "copy/public-copy.md").read_text(encoding="utf-8")
missing = [line for line in real.copy_candidates(approved) if real.norm_text(line) not in page]
for line in missing:
    print(f"FAIL: copy parity: public copy line missing from page: {line}")
sys.exit(1 if missing else print("PASS"))
'''
DESIGN_CHECK = REAL_CHECKS + '''import validate_design as real
real.measure = lambda page, widths: ({"phone": {"hidden_controls": 0, "embeds": 0}}, {}, {"not_read": "played"})
real.measured_failures = lambda *measured: []
sys.exit(real.main())
'''
PLAN_CHECK = REAL_CHECKS + '''import conversion_check as real
real.measure_phone = lambda page: None
real.PageCheck.check_phone = lambda self, phone: None
sys.exit(real.main())
'''
LOOK = '''import hashlib, json, sys
from pathlib import Path
only = "--look-only" in sys.argv
run, seen = Path(sys.argv[1]), [sys.argv[n + 1].split("=") for n, word in enumerate(sys.argv) if word == "--picture"]
look = run / "private/visual-check" / ("look-only" if only else "responsive-html")
look.mkdir(parents=True, exist_ok=True)
for role, width in (("full-390", 390), ("full-1440", 1440)) if not only else ():
    (look / "render" / role).mkdir(parents=True, exist_ok=True)
    (look / "render" / role / f"{width}.png").write_bytes(b"\\x89PNG " + role.encode())
(look / "round-1.json").write_text(json.dumps({"status": "passed", "average": 8.8, "failing_lines": [], "automatic_fails": [],
    "pictures": [{"role": role, "sha256": hashlib.sha256((run / path).read_bytes()).hexdigest()} for role, path in seen]}))
'''
PICTURED = '''from pathlib import Path
VIEWPORT_HEIGHT = 0
def main(argv):
    out = Path(argv[argv.index("--out") + 1]); out.mkdir(parents=True, exist_ok=True)
    (out / (argv[argv.index("--widths") + 1] + ".png")).write_bytes(b"\\x89PNG " + out.name.encode())
    return 0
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
# The account's funnel list: the funnel of this walk is new and has no domain.
FUNNELS = f'''from pathlib import Path
exec(compile(Path({str(REPO / SKILL6 / "tools/ghl_funnels_read.py")!r}).read_text(encoding="utf-8"), "ghl_funnels_read.py", "exec"))
def funnel_domain(location_id, **named):
    return {{"domain": False, "pages": ["page-1"]}}
'''
SESSION = '''import contextlib
@contextlib.contextmanager
def _live_browser_session(name):
    yield name
'''
# The browser that reads the draft back shows exactly the code the account was given; the adapter's own read-back judges it.
BROWSER = f'''import hashlib, shlex, sys
from pathlib import Path
from account import asked
import importlib.util
spec = importlib.util.spec_from_file_location("real_ghl_builder", {str(REPO / SKILL6 / "tools/ghl_builder.py")!r})
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
strip_non_visible_html = real.strip_non_visible_html
def render_check(url, marker, run_dir, step, timeout):
    dom = "".join(one["code"] or "" for one in asked())
    shown = marker in strip_non_visible_html(dom)
    said = {{"ok": shown, "marker_in_rendered_dom": shown, "http": 200, "render_errors": []}}
    for kind, content in (("dom", dom), ("png", "PNG"), ("console", "nothing")):  # the three files Skill 6's gate reads again
        kept = Path(run_dir) / "render" / f"served.{{kind}}"
        kept.write_text(content, encoding="utf-8")
        said.update({{f"{{kind}}_path": str(kept), f"{{kind}}_sha256": hashlib.sha256(kept.read_bytes()).hexdigest()}})
    return said
def browser_cmd(*argv):
    shot = "import sys; sys.argv[1] == 'screenshot' and open(sys.argv[2], 'wb').write(b'PNG')"
    return " ".join([shlex.join([sys.executable, "-c", shot]), *argv])
# The account's side of Skill 6's read of the saved page: the signed-in browser and the signed download are played.
# The read itself and the editor shape check are Skill 6's own.
import io, json, re, types, urllib.request
def signed_in(session, location_id, folder):
    Path(folder, "auth").mkdir()
    seed = {{"indexeddb": {{"entry": {{"value": {{"stsTokenManager": {{"accessToken": "played"}}}}}}}}}}
    Path(folder, "auth", "ghl-auth-seed.json").write_text(json.dumps(seed))
def evaluate(session, js, timeout=20):
    asked_for = re.search(r"/funnels/page/([\\w-]+)\\?locationId=([\\w-]+)", js)
    if not asked_for:
        return ""
    return json.dumps({{"status": 200, "body": {{"pageDataDownloadUrl": "https://saved.invalid/%s/%s" % asked_for.groups()}}}})
fetch = urllib.request.urlopen
def download(url, *more, **named):
    if not str(getattr(url, "full_url", url)).startswith("https://saved.invalid/"):
        return fetch(url, *more, **named)
    import ghl_rest_canvas
    page_id, location_id = url.split("/")[3:5]
    blob = ghl_rest_canvas.new_page_blob("<p>saved</p>", page_id=page_id, funnel_id="funnel-1", location_id=location_id)
    return io.BytesIO(json.dumps(blob).encode())
urllib.request.urlopen = download
sys.modules["ghl_form_builder"] = types.SimpleNamespace(_seed_and_land=signed_in, _eval=evaluate, _close_session=lambda location_id: None)
'''


B_WORDS = {"form_headline": "Save your place for the steady week."}


class Walk(unittest.TestCase):
    """The scratch box, what the agent types and what the owner answers. It holds no test of its own."""
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="ufa-f60-entry-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.box, self.run_dir = self.folder / "box", self.folder / "box/workspace/runs" / CLIENT / RUN
        (self.folder / "home").mkdir()
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.folder / "home"),
                    "OPENCLAW_ROOT": str(self.box), "PYTHONDONTWRITEBYTECODE": "1"}
        self.lay(f"{SKILL71}/scripts", {"validate_page.py": PAGE_CHECK, "validate_design.py": DESIGN_CHECK, "visual_repair.py": LOOK,
                                        "render_page.py": PICTURED,
                                        "visual_check.py": (REPO / SKILL71 / "scripts/visual_check.py").read_text(encoding="utf-8")})  # the real one, beside the played pictures
        self.lay(CONVERSION, {"conversion_check.py": PLAN_CHECK})
        self.lay(f"{SKILL6}/tools", {"account.py": ACCOUNT, "capability_probe.py": PROBE, "ghl_funnels_read.py": FUNNELS, "ghl_verify.py": SESSION, "ghl_builder.py": BROWSER})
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
    def typed(self, *words, code=0):
        """One command, in a process of its own: it ends with this exit code and prints one JSON line, which is handed back."""
        done = subprocess.run([sys.executable, "-m", "ufa.campaign.commands.run", *words], cwd=ENGINE, env=self.env,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual((code, 1, ""), (done.returncode, len(done.stdout.splitlines()), done.stderr), done.stdout)
        return json.loads(done.stdout)

    def file(self, name, content):
        path = self.folder / name
        path.write_text(json.dumps(content), encoding="utf-8")
        return str(path)

    def ask(self, action, inputs, *more, state="done"):
        said = records.check("result", self.typed("--client", CLIENT, "--run", RUN, "--action", action, "--inputs-file",
                                                  self.file(f"{action}.json", inputs), *more))
        self.assertEqual((action, RUN, state), (said["action"], said["run_id"], said["state"]), said["message"])
        return said["details"]

    def owners_inbox(self):
        """Command Center's approvals inbox, played by F53's stand-in behind a real address on this machine."""
        spec = importlib.util.spec_from_file_location("f60fu3_inbox", TESTS / "F53/_world.py")
        played = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(played)
        inbox = played.FakeCommandCenter(clock=lambda: datetime.now(timezone.utc))

        class Door(BaseHTTPRequestHandler):
            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
                status, said = inbox.request(self.command, self.path, self.headers, body, None)
                said = json.dumps(said).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)
            do_GET = do_POST = answer

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env.update(MISSION_CONTROL_URL=f"http://127.0.0.1:{server.server_port}", MC_API_TOKEN=played.TOKEN)
        return inbox

    def decided(self, inbox, action, inputs, words, *kinds):
        """Asked by the agent, said yes to by the owner in chat, asked again with that yes. Nothing is kept before the yes."""
        before = [self.kept(kind) for kind in kinds]
        asked = self.ask(action, inputs, state="waiting_on_owner")
        self.assertEqual(words, asked["plan"])
        self.assertEqual(before, [self.kept(kind) for kind in kinds], "nothing is saved before the owner's yes")
        inbox.owner_decides(asked["approval_id"], via="chat")
        return self.ask(action, inputs, "--approval", asked["approval_id"])

    # ---- what is on the disk ------------------------------------------------------------------------------
    def kept(self, kind):
        """The latest revision of every record of one kind, read from the box's store file."""
        return Store(host=OpenClawHost(home=self.box, settings={}), now=None).find(CLIENT, kind)

    def workspace(self, path):
        return (self.box / "workspace" / path).read_bytes()


class TestARealClientsWalk(Walk):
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
            "seo": {"title": "The steady week", "description": "Own your week.", "keywords": ["eyebrow words", "headline words", "section 1"], "author": "Example Company",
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

    def test_a_new_campaign_reaches_a_planned_page_with_the_owners_yes_and_the_run_script_alone(self):
        fixture, inbox = self.answered_intake(), self.owners_inbox()
        words = self.run_dir / "page/solo"  # the approved words Version B's first idea changes
        words.mkdir(parents=True)
        (words / "version-b-changes.json").write_text(json.dumps(B_WORDS), encoding="utf-8")
        (words / "version-b-approved-copy.md").write_text(B_WORDS["form_headline"] + "\n", encoding="utf-8")
        self.typed("connect", "--client", CLIENT, "--location", LOCATION, "--domain", "www.example.com",
                   "--timezone", "America/New_York", "--currency", "USD")
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.ask("offer.read_profile", {})

        # the offer: one question, one answer in the owner's words, one yes
        answers = {"offer_name": "The steady week", "primary_action": "Register", "quality_outcome": "Attended", "terms": "No card needed today.",
                   "start_date": "2027-02-04"}
        after = self.decided(inbox, "offer.answer", {"name": "audience_profile", "value": "Solo"}, 'The offer\'s audience_profile is "Solo"', "offer")
        while after["next_question"]:
            name = after["next_question"]["name"]
            value = answers.pop(name)
            after = self.decided(inbox, "offer.answer", {"name": name, "value": value}, f'The offer\'s {name} is "{value}"', "offer")
        self.assertEqual(({}, True), (answers, after["confirmed"]))

        # the audiences: proposed by the engine, kept by the owner
        self.assertEqual(["solo"], [one["tag"] for one in self.ask("audiences.propose", {"request": "One page for solo owners."})["audiences"]])
        self.assertEqual("confirmed", self.decided(inbox, "audiences.decide", {"decisions": [{"tag": "solo", "decision": "keep"}]},
                                                   "Audiences: keep solo", "audience_set")["status"])
        [groups] = self.kept("audience_set")
        self.assertEqual({one["body"]["given_by"]["id"] for one in self.kept("owner_word")}, {groups["body"]["confirmed_by"]["id"]})
        self.assertEqual(7, len(self.kept("owner_word")), "one yes for each decision")

        # the ad and the planned page
        ad = {"promise": fixture.copy_map["1"]["headline"], "offer": "The steady week"}  # the page must open with the ad's own promise
        brief = self.ask("ads.match_page", {"supplied_ad": ad, "intent": "one product"})["ad_match_brief"]
        self.ask("pages.plan", {"promise_id": "promise-1", "page_kind": "sales", "ad_match_brief": brief})
        [plan] = self.kept("page_plan")
        self.assertEqual([("solo", "solo")], [(one["tag"], one["page_key"]) for one in plan["body"]["audiences"]])
        self.assertEqual({"run-a:main:A", PAGE, "run-a:solo:B"}, {one["record_id"] for one in self.kept("page_revision")})
        self.assertIn(fixture.layout["id"], [one["body"]["design_record"]["layout"] for one in self.kept("page_revision")])
        self.assertEqual([], self.kept("skill06_publish"), "it is planned: nothing is live")


if __name__ == "__main__":
    unittest.main()
