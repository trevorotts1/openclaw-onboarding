"""RUN-CONTROL: opening the campaign, the sign-in link, a yes acted on and a refused read, by the run script on a registered box.

The box of `test_only_in_tests.py`. Command Center answers its funnel-runs routes too, and only a call that carries the box's own
public Host, as the real one does once its register of tenants is filled in. The app is off, so this box runs its campaigns itself; the
first test then turns it on, and from there the box hands every command to the app (F115).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_only_in_tests as only  # noqa: E402
import test_real_entry as entry  # noqa: E402

from ufa.campaign.commands.own_actions import NO_APP  # noqa: E402
from ufa.doors.cloud.door import DOOR_PATH  # noqa: E402

HOST, OPEN = "cc.example.com", "/funnel-runs/run-a/studio"
OPENCLAW = '''import json, sys
from pathlib import Path
with (Path(__file__).parent / "openclaw.jsonl").open("a") as book:
    book.write(json.dumps(sys.argv[1:]) + "\\n")
print(json.dumps({"payload": {"messageId": "77"}}))
'''
# The scheduler's own turn, eight days on: the week's report is written and the owner is asked to let it go out.
A_WEEK_ON = '''from datetime import datetime, timedelta, timezone
from ufa.campaign.composition import compose
for days in (0, 8):
    compose(now=lambda: datetime.now(timezone.utc) + timedelta(days=days)).scheduler.tick("client-a")
'''


class TestRunControl(only.TestWhatOnlyATestWroteBefore):
    def setUp(self):
        super().setUp()
        self.inbox, self.app_on, self.sent_to_the_app = self.owners_inbox(), False, []
        answer = self.inbox.request

        def request(method, url, headers, body, timeout):
            if headers.get("Host") != HOST:
                return 403, {"error": "unverified_tenant_registration"}
            if DOOR_PATH in url:
                self.sent_to_the_app.append(json.loads(body))
                return 200, {"ok": True, "chat_id": "chat-1"}
            if "/api/funnel-runs" not in url:
                return answer(method, url, headers, body, timeout)
            return (201, {"ok": True}) if method == "POST" else (200, {"mode": None, "pending_actions": [], "app": self.app_on, "open_path": OPEN, "events": []})
        self.inbox.request = request
        center = self.folder / "home/projects/command-center"
        (center / "scripts").mkdir(parents=True)
        (center / "scripts/mint-owner-login.ts").write_text("", encoding="utf-8")
        register = json.dumps({HOST: {"kind": "self", "tenantId": "self", "companyId": entry.CLIENT, "installationId": "box-1"}})
        (center / ".env.local").write_text(f"MC_TENANT_PUBLIC_URL=https://{HOST}\nMC_TENANT_REGISTRY_JSON='{register}'\n", encoding="utf-8")

    def test_the_campaign_opens_and_the_real_sender_finds_the_owners_chat_in_the_setting(self):
        self.lay("23-ai-workforce-blueprint/scripts", {})
        (self.box / "platform").symlink_to(entry.REPO / "platform")
        (self.box / "skills/shared-utils/resolve-owner-chat.sh").symlink_to(entry.REPO / "shared-utils/resolve-owner-chat.sh")
        (self.box / "openclaw.json").write_text("{}", encoding="utf-8")
        self.env["OPENCLAW_OWNER_CHAT_ID"] = only.OWNER_CHAT
        self.program("bin/openclaw.py", OPENCLAW)
        self.program("bin/npx", f"#!/bin/sh\necho https://{HOST}/login/once\n")
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.assertEqual({"app_turned_on": False, "open_path": OPEN, "say": NO_APP}, self.ask("campaign.open_workspace", {}))
        self.assertEqual({"sent": True}, self.ask("campaign.send_link", {}))
        sent = self.openclaw()[-1]
        self.assertEqual(only.OWNER_CHAT, sent[sent.index("--target") + 1])
        self.assertIn(f"https://{HOST}/login/once", sent[sent.index("--message") + 1])
        self.assertEqual([], self.sent_to_the_app)
        self.app_on, before = True, (self.kept("campaign"), self.openclaw())
        for action, inputs in (("campaign.open_workspace", {}), ("campaign.send_link", {}), ("campaign.set_mode", {"working_mode": "drive_it_myself"})):
            self.assertEqual({"app": {"ok": True, "chat_id": "chat-1"}}, self.ask(action, inputs, state="running"))
        self.assertEqual((["start_chat"] * 3, before), ([call["call"] for call in self.sent_to_the_app], (self.kept("campaign"), self.openclaw())))

    def test_a_yes_that_names_no_version_is_carried_out_once_for_the_version_that_stands(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        go = {"approval_id": self.yes(self.inbox, "plan_build", "campaign.set_mode", {"kind": "campaign", "id": entry.RUN})[1]}
        self.assertIn("The yes does not say: working_mode", self.refused("approval.act", go))
        go = {"approval_id": self.yes(self.inbox, "plan_build", "campaign.go", {"kind": "campaign", "id": entry.RUN})[1]}
        first = self.ask("approval.act", go)
        self.ask("campaign.set_mode", {"working_mode": "drive_it_myself"})  # the campaign moves on, and the same yes is pressed again
        self.assertEqual(first, self.ask("approval.act", go))
        # the schedule asks for its weekly report without a version: the owner's yes reaches the sender, which says what is missing
        subprocess.run([sys.executable, "-c", A_WEEK_ON], cwd=entry.ENGINE, env=self.env, check=True, capture_output=True, timeout=300)
        # in a month's first week last month's review is stored beside the week's report, and the owner is asked for the week's only
        starts = {r["report_id"]: r["period"]["start"] for r in self.kept("report")}
        asked, = [r for r in self.inbox.requests.values() if r["object_key"] in starts]
        self.assertEqual(max(starts.values()), starts[asked["object_key"]])
        self.inbox.owner_decides(asked["request_id"])
        self.assertIn("No proven email channel is connected", self.refused("approval.act", {"approval_id": asked["request_id"]}))

    def test_a_refused_read_says_why_and_not_cafs_own_notice(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.program("box/tools/convert-and-flow-cli/.venv/bin/python", "#!/bin/sh\necho 'Error: 401 the access key has ended' >&2\nexit 1\n")
        self.assertIn("401 the access key has ended", self.refused("records.read", {"what": "tags", "filter": {}}, code=4))


for name in dir(only.TestWhatOnlyATestWroteBefore):  # that file runs its own
    if name.startswith("test_"):
        setattr(TestRunControl, name, None)

if __name__ == "__main__":
    entry.unittest.main()
