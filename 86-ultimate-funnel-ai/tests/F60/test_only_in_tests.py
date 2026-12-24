"""ONLYINTESTS: what a step reads is written by a command a client's agent can type, never only by a test.

The box of `test_real_entry.py`, and on it the programs the engine asks for, played where the client's own would stand: `openclaw`
on the PATH, and the Python that Skill 44's real `caf` starts, in the folder its installer makes. Everything else is typed.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_real_entry as entry  # noqa: E402

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.core.store import Store  # noqa: E402

OWNER_CHAT, FORM, FLOW = "7000000001", {"kind": "form", "id": "run-a:solo"}, {"kind": "workflow", "id": "run-a:solo"}
SKILL44 = "44-convert-and-flow-operator/tools/engine"
# OpenClaw as Skill 71 and the message senders ask it: a worker reads its brief and writes what it asks for.
OPENCLAW = '''import json, os, re, sys
from pathlib import Path
argv = sys.argv[1:]
with (Path(__file__).parent / "openclaw.jsonl").open("a") as book:
    book.write(json.dumps({"argv": argv, "session": os.environ.get("OPENCLAW_SESSION_ID"), "reviewer": os.environ.get("SKILL71_REVIEWER_SESSION")}) + "\\n")
if argv[0] == "agent":
    brief = Path(argv[argv.index("--message-file") + 1]).read_text(encoding="utf-8")
    draft = re.search(r"draft_file=(\\S+)", brief)
    if draft:
        file = Path(re.search(r"The run folder is (.+)", brief).group(1)) / draft.group(1)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"changes": [{"old_text": Path(__file__).with_name("old.txt").read_text(encoding="utf-8"), "new_text": "Own the week you want."}]}))
'''
# The client's Convert & Flow account behind the real `caf`: F26's stand-in, and the fields of the location in a file.
CAF = f'''import json, sys
from pathlib import Path
sys.path.insert(0, {str(entry.TESTS / "F26")!r})
from f26_kit import FakeSkill44
kept = Path(__file__).with_suffix(".json")
world = json.loads(kept.read_text()) if kept.is_file() else {{"fields": [], "active": {{}}}}
argv = [word for word in sys.argv[3:] if word != "--json"]
if argv[0] == "--location-id":
    argv = argv[2:]
if argv[:2] == ["locations", "custom-fields"]:
    answer = {{"customFields": world["fields"]}}
elif argv[:2] == ["custom-fields", "create"]:
    answer = {{"id": f"field-{{len(world['fields']) + 1}}", "name": argv[argv.index("--name") + 1], "dataType": argv[argv.index("--data-type") + 1]}}
    world["fields"].append(answer)
else:
    skill44 = FakeSkill44()
    skill44.active = world["active"]
    done = skill44._caf(argv, ".")
    if done["exit_code"]:
        sys.exit(done["error_output"])
    answer = json.loads(done["output"])
kept.write_text(json.dumps(world))
print(json.dumps(answer))
'''


class TestWhatOnlyATestWroteBefore(entry.TestARealClientsWalk):
    test_a_client_is_walked_from_an_account_to_a_counted_sale_by_the_run_script_alone = None
    test_a_new_campaign_reaches_a_planned_page_with_the_owners_yes_and_the_run_script_alone = None

    def setUp(self):
        super().setUp()
        self.lay(SKILL44, {})
        (self.folder / "home/.openclaw").symlink_to(self.box)
        (self.box / "openclaw.json").write_text(json.dumps({"channels": {"telegram": {"allowFrom": [OWNER_CHAT]}}}), encoding="utf-8")
        self.program("bin/openclaw.py", OPENCLAW)
        self.program("bin/openclaw", f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/openclaw.py" "$@"\n')
        venv = "box/tools/convert-and-flow-cli/.venv/bin"
        self.program(f"{venv}/activate", "")
        self.program(f"{venv}/played.py", CAF)
        self.program(f"{venv}/python", f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/played.py" "$@"\n')
        self.env.update(PATH=f"{self.folder}/bin:{self.env['PATH']}", GOHIGHLEVEL_API_KEY="made-up-access-value", GOHIGHLEVEL_LOCATION_ID=entry.LOCATION,
                        GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN="made-up-refresh-value", COMPANY_SLUG="company-a")

    def program(self, path, text):
        file = self.folder / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        file.chmod(0o755)

    def connect(self, *more):
        return self.typed("connect", "--client", entry.CLIENT, "--location", entry.LOCATION, "--domain", "www.example.com",
                          "--timezone", "America/New_York", "--currency", "USD", *more)

    def refused(self, action, inputs, *more, code=3):
        done = subprocess.run([sys.executable, "-m", "ufa.campaign.commands.run", "--client", entry.CLIENT, "--run", entry.RUN, "--action", action,
                               "--inputs-file", self.file("refused.json", inputs), *more], cwd=entry.ENGINE, env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(code, done.returncode, done.stdout + done.stderr)
        return done.stderr or json.loads(done.stdout)["message"]

    def yes(self, inbox, kind, action, thing, **more):
        """The owner's yes in Command Center, asked for by the agent."""
        asked = self.ask("approval.ask", {"request": {
            "kind": kind, "action": action, "object": thing, "plan": f"Do {action} for this campaign.", "audience": "Solo owners", "amount": None,
            "undo": "Put it back as it was.", "expires_at": records.time_text(datetime.now(timezone.utc) + timedelta(days=2)), **more}},
            "--target-file", self.file("target.json", {name: thing[name] for name in ("kind", "id")}))
        inbox.owner_decides(asked["approval_id"])
        return "--approval", asked["approval_id"]

    def openclaw(self):
        book = self.folder / "bin/openclaw.jsonl"
        return [json.loads(line) for line in book.read_text(encoding="utf-8").splitlines()] if book.is_file() else []

    def built(self):
        fixture = self.answered_intake()
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.ask("page.build", {
            "page_key": "solo", "page_kind": "sales", "promise_id": "promise-1", "offer_revision": 1, "design_system": 2,
            "visitor_temperature": "cold", "ad_match_brief": None, "form_id": None, "picture_limit": 0, "picture_approval_id": None})
        return fixture

    def installed(self):
        self.ask("page.install", {
            "page_key": "solo", "version": "A", "revision": 1, "funnel_id": None, "funnel_name": "Steady week", "page_id": None,
            "page_name": "Solo owners", "path": "/solo", "chooser_file": None,
            "seo": {"title": "The steady week", "description": "Own your week.", "keywords": ["steady week"], "author": "Example Company",
                    "canonical": "https://www.example.com/solo"}})

    def live(self):
        # the owner has put the page live by hand; its address goes on record
        self.ask("destination.save", {
            "destination_id": None, "promise_id": "promise-1", "target": {"kind": "page", "ref": "page-1"}, "approved_tags": ["solo"],
            "default_page_key": "solo", "default_approval_id": None, "pages": [{
                "page_key": "solo", "address": "https://www.example.com/solo", "rules": {}, "state": "published",
                "versions": [{"version": "A", "revision": 1, "page_id": "page-1"}]}]})

    def test_a_follow_up_is_drafted_reviewed_and_switched_on(self):
        inbox = self.owners_inbox()
        self.built()
        self.installed()
        plan = self.ask("form.prerequisites", {"page_key": "solo", "tags": ["ufa-solo-a"], "fields": [
            {"key": "visit_ref", "label": "Visit", "type": "hidden"}, {"key": "aud", "label": "Audience", "type": "hidden"}]},
            *self.yes(inbox, "automation_write", "form.prerequisites", FORM))
        form = self.ask("form.build", {"page_key": "solo", "version": "A", "plan_file": plan["plan_file"]})["form_id"]
        self.live()
        (self.run_dir / "emails").mkdir()
        (self.run_dir / "emails/1.html").write_text("<p>Thanks for signing up. See you Thursday at 7.</p>", encoding="utf-8")
        draft = {"page_key": "solo", "form_id": form, "start_tag": "ufa-solo-a", "re_entry": "once",
                 "emails": [{"subject": "Your seat is saved", "body_file": "emails/1.html"}]}
        flow = self.ask("follow_up.draft", draft, *self.yes(inbox, "automation_write", "follow_up.draft", FLOW), *self.yes(
            inbox, "plan_build", "follow_up.draft", FLOW, plan_answers={"publish": "DRAFT", "reentry": "ONCE"}))["workflow_id"]
        thing = {"kind": "workflow", "id": flow}
        approvals = (*self.yes(inbox, "publish", "follow_up.turn_on", thing), *self.yes(inbox, "automation_write", "follow_up.turn_on", thing))
        self.assertIn("no independent review", self.refused("follow_up.turn_on", {"workflow_id": flow}, *approvals))
        self.assertTrue(self.ask("follow_up.review", {"page_key": "solo", "review": {
            "workflow_id": flow, "builder_model": "builder-model", "reviewer_model": "reviewer-model", "passed": True,
            "qc": {"exit_code": 0, "checklist_complete": True}}})["independent"])
        self.assertTrue(self.ask("follow_up.turn_on", {"workflow_id": flow}, *approvals)["switched_on"])

    def test_a_whole_funnel_goes_on_as_its_stages_are_marked(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.assertIn("Only the CEO", self.refused("full_funnel.start", {"offer_revision": 1}))
        self.ask("full_funnel.start", {"offer_revision": 1}, "--agent", "ceo")
        self.ask("campaign.go", {})  # P0 is a department's work: the queue says so, and nothing fails
        self.assertIn("P4", self.gate())
        self.assertIn("is not a file of this run", self.refused("full_funnel.mark", {"stage": "P0", "status": "done", "result_ref": "offer-spec.json"}))
        for stage, status, file, due in (
                ("P0", "done", "offer-spec.json", ["P1"]), ("P1", "done", "funnel-spec.json", ["P2", "P2e"]), ("P2", "approved", "copy.json", ["P3"]),
                ("P2e", "approved", "email-sequence.json", []), ("P3", "done", "assets-manifest.json", ["P4"])):
            (self.run_dir / file).parent.mkdir(parents=True, exist_ok=True)
            (self.run_dir / file).write_text("{}", encoding="utf-8")
            self.assertEqual(due, self.ask("full_funnel.mark", {"stage": stage, "status": status, "result_ref": file})["due"])
        self.assertEqual("", self.gate(), "the pages may be built now")
        jobs = Store(host=OpenClawHost(home=self.box, settings={}), now=lambda: datetime.now(timezone.utc)).jobs(entry.CLIENT, entry.RUN)
        self.assertEqual([("P0", "done"), ("P1", "done"), ("P2", "done"), ("P2e", "done"), ("P3", "done"), ("P4", "queued")],
                         sorted((job["inputs"]["stage"], job["state"]) for job in jobs), "a step done from its work order is not left as waiting")

    def gate(self):
        """What the whole-funnel gate still misses before the pages (P4) may be built."""
        done = subprocess.run([sys.executable, "-c", "from ufa.campaign.composition import compose\n"
                               f"answer = compose().full_funnel_gate.may_start({entry.CLIENT!r}, {entry.RUN!r}, 'P4')\n"
                               "print('' if answer['allowed'] else 'P4 waits: ' + ' '.join(answer['missing']))"],
                              cwd=entry.ENGINE, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual("", done.stderr)
        return done.stdout.strip()

    def test_a_page_is_changed_by_asking_through_a_worker_session(self):
        fixture = self.built()
        self.program("bin/old.txt", fixture.copy_map["1"]["headline"])
        said = self.ask("page.change_by_asking", {"page_key": "solo", "version": "A", "revision": 1, "instruction": "Make the headline shorter."})
        self.assertEqual(("text_changes", ["Own the week you want."]), (said["answer"], [one["new_text"] for one in said["changes"]]))
        [asked] = self.openclaw()
        self.assertEqual(["agent", "--local", "--session-id", asked["session"], "--message-file"], asked["argv"][:5])
        self.assertIsNone(asked["reviewer"])

    def test_changed_words_can_be_put_back_live_and_the_lock_of_a_restore_that_did_not_verify_is_lifted(self):
        inbox = self.owners_inbox()
        fixture = self.built()
        self.installed()
        self.live()
        self.ask("page.change_text", {"page_key": "solo", "version": "A", "revision": 1, "offset": None,
                                      "old_text": fixture.copy_map["1"]["headline"], "new_text": "Own the week you want."})
        [release] = self.kept("release")
        page = {"page_key": "solo", "version": "A", "revision": 1, "release_id": release["release_id"]}
        target = ("--target-file", self.file("release.json", {"kind": "release", "id": release["release_id"]}))
        yes = self.yes(inbox, "publish", "page.restore", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
        self.refused("page.restore", page, *yes, *target, code=4)  # this box reaches no live page to read back
        self.assertEqual("locked", self.locked())
        self.ask("page.unlock", {"page_key": "solo"})
        self.assertEqual("", self.locked())

    def locked(self):
        done = subprocess.run([sys.executable, "-c", "from ufa.campaign.composition import compose\n"
                               f"print('locked' if compose().recovery.switches_locked({entry.CLIENT!r}, {entry.RUN!r}, 'solo') else '')"],
                              cwd=entry.ENGINE, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual("", done.stderr)
        return done.stdout.strip()

    def test_the_owner_is_told_in_the_owners_own_chat_and_once(self):
        tell = ("from ufa.adapters.access.host import OpenClawHost\nhost = OpenClawHost()\n"
                "print(host.message_owner('client-a', 'Your page is ready.', message_key='ready-1')['state'])\n"
                "print(host.start_skill71_worker('client-a', 'run-a', 'reviewer', 'Score the page.')['state'])")
        for _ in range(2):  # each command and each tick is a process of its own
            done = subprocess.run([sys.executable, "-c", tell], cwd=entry.ENGINE, env=self.env, capture_output=True, text=True, timeout=120)
            self.assertEqual(("sent\nstarted\n", ""), (done.stdout, done.stderr))
        sent, first, second = self.openclaw()
        self.assertEqual(["message", "send", "--channel", "telegram", "--target", OWNER_CHAT, "--message", "Your page is ready."], sent["argv"])
        self.assertTrue(first["reviewer"] == first["session"] != second["session"], "a reviewer can name its own new session")

    def test_a_booking_brings_its_start_and_an_attendance_follows(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})

        def count(kind, name, **record):
            return self.typed("count", "--client", entry.CLIENT, "--run", entry.RUN, "--kind", kind, "--file", self.file(name, [record]))["counted"]
        starts = records.time_text(datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2))
        booking = {"calendar_id": "calendar-1", "booking_source": "convert_and_flow", "event_id": "call-1"}
        first = {**booking, "booking_record_id": "booking-1", "contact_id": "contact-a",
                 "event": {"title": "Your first call", "starts_at": starts, "zone": "America/New_York", "owner_id": "owner-1"}}
        self.assertEqual([1, 0], [count("booking", "one.json", **first), count("booking", "again.json", **first)])
        self.assertEqual(1, count("booking", "two.json", **booking, booking_record_id="booking-2", contact_id="contact-b"), "the start is known now")
        self.assertEqual(["booking", "booking"], [line["outcome_kind"] for line in self.kept("assignment_outcome")])

    def test_an_ad_draft_comes_out_as_an_export_once_the_ad_accounts_are_named(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        store = Store(host=OpenClawHost(home=self.box, settings={}), now=lambda: datetime.now(timezone.utc))
        creative = contract_tests.example("creative")  # what ads.write keeps
        [campaign] = self.kept("campaign")
        store.put("creative", {**creative, **{name: campaign[name] for name in records.SCOPE}})
        ad = {"channel": "meta", "ad_set_id": "ads-1", "creative_ids": [creative["creative_id"]],
              "links": [{"page_key": "solo", "audience_tag": "solo", "place": "meta", "address": "https://www.example.com/solo?aud=solo"}]}
        self.assertIn("names no approved PLAi workspace", self.refused("ads.draft", ad))
        self.assertTrue(self.connect("--ad-workspace-id", "plai-1", "--ad-account-id", "account-1", "--channel", "meta")["changed"])
        self.assertEqual("review_only_export", self.ask("ads.draft", ad)["mode"])



if __name__ == "__main__":
    entry.unittest.main()
